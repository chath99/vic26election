#!/usr/bin/env python3
"""Build the password-protected 2026 VIC polling booth dashboard (index.html) from an ABC booth-results scrape.

Standalone version of the '2026 polling booth analysis' notebook (Steps 5-8 maps + both export cells).
See build_encrypted_dashboard.md for how it works and how to run it.

Usage:
    python3 build_encrypted_dashboard.py                      # latest data folder, writes index.html
    python3 build_encrypted_dashboard.py --data-dir 261203-0923 --save-plain

Password: DASHBOARD_PASSWORD environment variable, else DASHBOARD_PASSWORD=... in variables.env (project folder).
The password is never printed or written anywhere.
"""
import argparse
import base64
import gzip
import hashlib
import html
import json
import os
import re
import sys

import folium
import geopandas as gpd
import pandas as pd
import shapely
import shapely.ops
from branca.element import MacroElement
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from jinja2 import Template
from shapely import MultiPoint, voronoi_polygons

# ----------------------------------------------------------------------------------------------------------------------
# Config (same as the notebook's 'Imports and chart config' cell)
# ----------------------------------------------------------------------------------------------------------------------
DEFAULT_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR_PATTERN = re.compile(r'^\d{6}-\d{4}$')     # scrape folders are named yymmdd-hhmm (Melbourne time)
RESULTS_FILE = 'vic2026_booth_results_long.csv'
SOURCES_FILE = 'vic2026_booth_map_sources.csv'
DISTRICT_SHP_REL = 'STATE_ASSEMBLY_2022/STATE_ASSEMBLY_2022.shp'
DOP_DIR_REL = 'vec-preferences/data'               # VEC distributions of preferences (vec-preferences/README.md)
DOP_FILES = {'counts': 'vic2026_dop_counts.csv', 'flows': 'vic2026_dop_flows.csv', 'summary': 'vic2026_dop_summary.csv'}
CENSUS_DIR_REL = 'census-analysis/data'           # 2021 Census, from census-analysis/prepare_census.py (its README)
CENSUS_FILES = {'sa1': 'sa1_census_2021_vic.csv', 'mb': 'mb_2021_vic.csv', 'vars': 'census_variables.csv'}
DEMOG_FILE = 'booth_demographics_2021.csv'         # Step 10 output: booths x demographics (written to the data folder)
VICGRID = 'EPSG:7899'   # GDA2020 Vicgrid (metres), CRS of the district shapefile
WGS84 = 'EPSG:4326'

ENV_KEY = 'DASHBOARD_PASSWORD'
ENV_FILE_NAME = 'variables.env'
ENCRYPTED_FILE_NAME = 'index.html'                  # GitHub Pages home page
PLAIN_FILE_NAME = '2026 polling booth maps.html'    # unencrypted copy (only with --save-plain)
KDF_ROUNDS = 600_000
MIN_PASSWORD_LENGTH = 15

# CoM colours (see com-colours skill)
COM = {
    'grey':       {900: '#080809', 800: '#16161A', 700: '#23242B', 600: '#30323B', 500: '#3C404B',
                   400: '#5D616C', 300: '#C4C6CA', 200: '#D4D6DB', 100: '#F2F3F4', 50: '#F7F7F7'},
    'mardi_gras': {900: '#511B40', 800: '#672252', 700: '#7B2962', 600: '#963177', 500: '#BD3E96',
                   400: '#C658A4', 300: '#D076B4', 200: '#DFA2CD', 100: '#EECDE4', 50: '#F7E8F3'},
    'mid_blue':   {900: '#0F3147', 800: '#154260', 700: '#1B567E', 600: '#226A9B', 500: '#277BB4',
                   400: '#2D8CCD', 300: '#60AADC', 200: '#ADCCEB', 100: '#CDE4F4', 50: '#EAF4FA'},
    'purple':     {900: '#363361', 800: '#423E75', 700: '#4D4989', 600: '#565199', 500: '#645FAA',
                   400: '#6E69AF', 300: '#8E8AC1', 200: '#AEACD3', 100: '#CFCDE4', 50: '#DFDEED'},
    'orange':     {900: '#7D4003', 800: '#9B4F03', 700: '#B95F04', 600: '#D76E04', 500: '#F07B05',
                   400: '#FA8814', 300: '#FB942D', 200: '#FCB873', 100: '#FDCC9B', 50: '#FEE6CD'},
}
PRIMARY = COM['mardi_gras'][500]

# Party colours (as 2022; ONP added for 2026, CoM Orange 500)
PARTY_COLOURS = {'ALP': '#E13940', 'LIB': '#1C4F9C', 'NAT': '#006644', 'GRN': '#10C25B', 'IND': '#00A9A5',
                 'ONP': COM['orange'][500]}
MINOR_PARTY_COLOUR = COM['grey'][500]   # any other party that makes a booth's top 4 (or leads a booth)
OTHER_COLOUR = COM['grey'][300]         # 'Other' bar (all parties outside the booth's top 4, incl. ABC 'Others')
NO_RESULTS_COLOUR = COM['grey'][400]    # booths not yet reported
OTHERS = 'Others'                       # ABC's residual group (everything outside a booth's top 5)

# Interactive map basemap: Esri World Gray Canvas (no API key)
BASEMAP_TILES = 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}'
BASEMAP_ATTR = 'Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ'
MAP_CENTRE = [-37.0, 144.9]
MAP_ZOOM = 7

CELL_FILL_OPACITY = 0.55   # Voronoi / district fill (Steps 5, 7, 8)
BAR_MAX_PX = 120           # hover bar width for a 100% share
TOP_N = 4                  # parties shown in the hover bars (rest = 'Other')

# Step 6 selector
SELECT_PARTIES = ['ALP', 'LIB', 'GRN', 'NAT', 'ONP']
SELECT_ORDER = SELECT_PARTIES + ['Other']
SHARE_EDGES = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 1.0001]
SHARE_LABELS = ['under 10%', '10-20%', '20-30%', '30-40%', '40-50%', '50% or more']
RAMP_MIX = [0.12, 0.3, 0.45, 0.6, 0.8, 1.0]   # how far each class is from white towards the party colour
NOT_STOOD_COLOUR = COM['grey'][100]           # party not in the booth's ABC top 5
CHORO_OPACITY = 0.75
INITIAL_PARTY = 'ALP'

# Step 10 demographics by booth catchment (Census 2021)
DEMOG_MIN_VOTES = 200       # election-day booths with fewer formal votes get no catchment
DEMOG_MIN_PERSONS = 100     # catchments with fewer usual residents show as missing, not 0
DEMOG_DOT_RADIUS = 3.5      # booth dots on the demographics tab, coloured by leading primary party
DEMOG_OUTLINE_INSET_M = 150 # district winner outlines on the demographics tab sit this far inside the boundary
DEMOG_CLASSES = 5           # quantile classes per variable
DEMOG_HUE = COM['mid_blue'][800]
DEMOG_RAMP_MIX = [0.12, 0.3, 0.5, 0.72, 1.0]  # how far each class is from white towards DEMOG_HUE
DEMOG_MISSING_COLOUR = COM['grey'][200]
DEMOG_SIMPLIFY_M = 60       # catchment simplification tolerance (metres, as one coverage)
DEMOG_AREA_TOL = 1e-6       # catchments must cover each district (and not overlap) to this share of its area
INITIAL_DEMOG = 'pct_bachelor_plus'


# ----------------------------------------------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------------------------------------------
def log(msg):
    print(msg, flush=True)


def swatch(colour, kind='dot'):
    """Small HTML colour key for layer-control (legend) labels."""
    if kind == 'dot':
        return f'<span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:{colour};margin:0 4px"></span>'
    if kind == 'ring':
        return f'<span style="display:inline-block;width:8px;height:8px;border-radius:50%;border:1.5px solid {colour};margin:0 4px"></span>'
    if kind == 'box':
        return f'<span style="display:inline-block;width:12px;height:10px;background:{colour};opacity:0.7;margin:0 4px"></span>'
    return f'<span style="display:inline-block;width:16px;border-top:2px solid {colour};margin:0 4px 3px"></span>'


def mix_white(hex_colour, t):
    rgb = [int(hex_colour[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(255 + (c - 255) * t):02X}' for c in rgb)


def party_colour(p):
    return OTHER_COLOUR if p == 'Other' else PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR)


def party_bars_html(g):
    """Hover bar chart: the group's top 4 parties plus one 'Other' bar (incl. the ABC's 'Others')."""
    named = g[g.party_code != OTHERS].sort_values('votes', ascending=False)
    top = named.head(TOP_N)[['party_code', 'votes', 'share']]
    rest = pd.concat([named.iloc[TOP_N:], g[g.party_code == OTHERS]])
    if len(rest):
        top = pd.concat([top, pd.DataFrame({'party_code': ['Other'], 'votes': [rest.votes.sum()], 'share': [rest.share.sum()]})])
    rows = ''.join(
        f'<tr><td style="padding-right:6px">{html.escape(p)}</td>'
        f'<td><div style="width:{max(BAR_MAX_PX * s, 1):.0f}px;height:9px;background:{party_colour(p)}"></div></td>'
        f'<td style="padding-left:6px;text-align:right">{s:.1%}</td></tr>'
        for p, s in zip(top.party_code, top.share))
    return (f'<table style="font-size:11px;margin-top:6px;border-collapse:collapse">{rows}</table>'
            f'<span style="font-size:10px;color:{COM["grey"][400]}">{g.votes.sum():,.0f} primary votes counted so far</span>')


def new_map():
    """Blank interactive map on the Esri grey basemap."""
    m = folium.Map(location=MAP_CENTRE, zoom_start=MAP_ZOOM, tiles=None, prefer_canvas=True)
    folium.TileLayer(BASEMAP_TILES, attr=BASEMAP_ATTR, name='Esri World Gray Canvas', max_zoom=16).add_to(m)
    return m


def finish_map(m):
    """Add the legend with layer toggles (always open)."""
    folium.LayerControl(collapsed=False, position='topright').add_to(m)
    return m


# ----------------------------------------------------------------------------------------------------------------------
# Custom Leaflet layers (same as the notebook)
# ----------------------------------------------------------------------------------------------------------------------
class DistrictZoom(MacroElement):
    """Drop-down (top left) that zooms the map to the chosen Assembly district; 'All Victoria' resets the view."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    (function() {
        var map = {{ this._parent.get_name() }};
        var bounds = {{ this.bounds_json }};
        var ctl = L.control({position: 'topleft'});
        ctl.onAdd = function() {
            var div = L.DomUtil.create('div', 'leaflet-bar');
            var opts = '<option value="">All Victoria</option>' + Object.keys(bounds).map(function(k) {
                return '<option value="' + k + '">' + k + '</option>'; }).join('');
            div.innerHTML = '<select style="font-size:12px;padding:3px;background:white;border:none">' + opts + '</select>';
            L.DomEvent.disableClickPropagation(div);
            L.DomEvent.disableScrollPropagation(div);
            div.querySelector('select').onchange = function(e) {
                var b = bounds[e.target.value];
                if (b) { map.fitBounds(b, {padding: [10, 10]}); }
                else { map.setView({{ this.centre }}, {{ this.zoom }}); }
            };
            return div;
        };
        ctl.addTo(map);
    })();
    {% endmacro %}
    """)

    def __init__(self, districts_gdf):
        super().__init__()
        self._name = 'DistrictZoom'
        b = districts_gdf.to_crs(WGS84).set_index('district_label').bounds.sort_index()
        self.bounds_json = json.dumps({d: [[r.miny, r.minx], [r.maxy, r.maxx]] for d, r in b.iterrows()})
        self.centre, self.zoom = json.dumps(MAP_CENTRE), MAP_ZOOM


class CompactPoints(folium.map.Layer):
    """Circle markers drawn from one GeoJSON blob (radius, colour and hover text per point). interactive=False: no
    hover or click, so the mouse reaches the Voronoi cell underneath (tips are then ignored)."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    var {{ this.get_name() }} = L.geoJSON({{ this.data }}, {
        pointToLayer: function(f, ll) {
            var mk = L.circleMarker(ll, {radius: f.properties.r, fillColor: f.properties.c, fill: true,
                                         interactive: {{ this.interactive }}, fillOpacity: {{ this.fill_opacity }},
                                         color: {{ this.stroke }}, weight: {{ this.weight }}});
            {% if this.interactive == 'true' %}mk.bindTooltip(f.properties.t);{% endif %}
            return mk;
        }
    });
    {% if this.show %}{{ this.get_name() }}.addTo({{ this._parent.get_name() }});{% endif %}
    {% endmacro %}
    """)

    def __init__(self, df, tips, radius, colours, name, show=True, control=True,
                 stroke='white', weight=0.6, fill_opacity=0.8, interactive=True):
        super().__init__(name=name, overlay=True, control=control, show=show)
        self._name = 'CompactPoints'
        tips = tips if interactive else [''] * len(df)
        feats = [{'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [round(x, 5), round(y, 5)]},
                  'properties': {'t': t, 'r': round(float(r), 2), 'c': c}}
                 for x, y, t, r, c in zip(df.longitude, df.latitude, tips, radius, colours)]
        self.data = json.dumps({'type': 'FeatureCollection', 'features': feats})
        self.stroke, self.weight, self.fill_opacity = json.dumps(stroke), weight, fill_opacity
        self.interactive = json.dumps(bool(interactive))


class HoverCells(folium.map.Layer):
    """Voronoi cells in one fill colour (one toggleable legend layer), with the hover text on the cell (properties.t).
    If cells carry properties.k (EVC map), clicking a cell outlines it and draws a dot on each listed district centroid
    (k.ll, filled k.c, hover k.t), joined by a dashed line to the site (properties.o). Clicking another cell swaps
    them; clicking the map clears them."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    var {{ this.get_name() }} = L.geoJSON({{ this.data }}, {
        style: function(f) {
            return {fillColor: {{ this.colour }}, fillOpacity: {{ this.opacity }}, color: 'white', weight: 0.4};
        },
        onEachFeature: function(f, lyr) {
            lyr.bindTooltip(f.properties.t, {sticky: true});
            if (!f.properties.k) { return; }
            lyr.on('click', function(e) {
                L.DomEvent.stopPropagation(e);
                var m = {{ this._parent.get_name() }};
                if (!m._linkSel) {
                    m._linkSel = L.featureGroup().addTo(m);
                    m.on('click', function() {
                        m._linkSel.clearLayers();
                        if (m._linkPrev) { m._linkPrev.setStyle({color: 'white', weight: 0.4}); m._linkPrev = null; }
                    });
                }
                m._linkSel.clearLayers();
                if (m._linkPrev) { m._linkPrev.setStyle({color: 'white', weight: 0.4}); }
                lyr.setStyle({color: {{ this.highlight }}, weight: 2.5});
                m._linkPrev = lyr;
                f.properties.k.forEach(function(k) {
                    L.polyline([f.properties.o, k.ll], {color: {{ this.highlight }}, weight: 1, dashArray: '4 4',
                                                       interactive: false}).addTo(m._linkSel);
                    L.circleMarker(k.ll, {radius: 7, color: 'white', weight: 1.5, fill: true, fillColor: k.c, fillOpacity: 0.95})
                     .bindTooltip(k.t).on('click', L.DomEvent.stopPropagation).addTo(m._linkSel);
                });
            });
        }
    });
    {% if this.show %}{{ this.get_name() }}.addTo({{ this._parent.get_name() }});{% endif %}
    {% endmacro %}
    """)

    def __init__(self, geojson, colour, name, opacity=0.55, highlight=COM['grey'][800], show=True):
        super().__init__(name=name, overlay=True, control=True, show=show)
        self._name = 'HoverCells'
        self.data = geojson if isinstance(geojson, str) else json.dumps(geojson)
        self.colour, self.highlight, self.opacity = json.dumps(colour), json.dumps(highlight), opacity


class PartyChoropleth(folium.map.Layer):
    """Voronoi cells filled by the selected party's share, with a drop-down + legend (bottom left) that restyles
    the one cell layer in place. Hovering a cell shows the booth, the selected party's share and the bar chart."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    var {{ this.get_name() }}_party = {{ this.initial }};
    var {{ this.get_name() }}_style = function(f) {
        return {fillColor: f.properties.c[{{ this.get_name() }}_party], fillOpacity: {{ this.opacity }},
                color: 'white', weight: 0.4};
    };
    var {{ this.get_name() }} = L.geoJSON({{ this.data }}, {
        style: {{ this.get_name() }}_style,
        onEachFeature: function(f, lyr) {
            lyr.bindTooltip(function() {
                var p = {{ this.get_name() }}_party, s = f.properties.s[p];
                var txt = f.properties.nr ? 'not yet reported' : (s === null ? "not in booth's top 5" : (s * 100).toFixed(1) + '%');
                return '<b>' + f.properties.n + '</b><br>' + f.properties.d + ' district<br><b>' + p + ': ' + txt + '</b>' + f.properties.b;
            }, {sticky: true});
        }
    });
    {{ this.get_name() }}.addTo({{ this._parent.get_name() }});
    (function() {
        var map = {{ this._parent.get_name() }}, lyr = {{ this.get_name() }};
        var legends = {{ this.legends }};
        var ctl = L.control({position: 'bottomleft'});
        ctl.onAdd = function() {
            var div = L.DomUtil.create('div', 'leaflet-bar');
            div.style.background = 'white'; div.style.padding = '6px 8px'; div.style.fontSize = '12px';
            var opts = Object.keys(legends).map(function(k) {
                return '<option value="' + k + '"' + (k === {{ this.initial }} ? ' selected' : '') + '>' + k + '</option>'; }).join('');
            div.innerHTML = '<b>Party primary vote share</b><br><select style="font-size:12px;margin:4px 0">' + opts +
                            '</select><div class="choro-legend"></div>';
            var leg = div.querySelector('.choro-legend');
            leg.innerHTML = legends[{{ this.initial }}];
            L.DomEvent.disableClickPropagation(div);
            L.DomEvent.disableScrollPropagation(div);
            div.querySelector('select').onchange = function(e) {
                {{ this.get_name() }}_party = e.target.value;
                lyr.setStyle({{ this.get_name() }}_style);
                leg.innerHTML = legends[e.target.value];
            };
            return div;
        };
        ctl.addTo(map);
    })();
    {% endmacro %}
    """)

    def __init__(self, geojson, legends, initial, name, opacity=0.75):
        super().__init__(name=name, overlay=True, control=True, show=True)
        self._name = 'PartyChoropleth'
        self.data, self.legends, self.initial = json.dumps(geojson), json.dumps(legends), json.dumps(initial)
        self.opacity = opacity


class DemogChoropleth(folium.map.Layer):
    """Booth catchments filled by one Census variable, with a drop-down + legend (bottom left) like PartyChoropleth.
    Each feature holds every variable's value once (properties.v, in the order of vars); the colours come from each
    variable's quantile edges, so changing the variable only restyles the one layer. Missing values (too few residents,
    or no median) are grey. Hover: booth, district, persons, the chosen variable in bold, then all the variables."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    var {{ this.get_name() }}_meta = {{ this.meta }};
    var {{ this.get_name() }}_sel = {{ this.initial }};
    var {{ this.get_name() }}_fmt = function(m, x) {
        if (x === null) { return 'no data'; }
        if (m.unit === '%') { return (x * 100).toFixed(1) + '%'; }
        if (m.unit === '$/week') { return '$' + Math.round(x).toLocaleString('en-AU') + '/week'; }
        return x.toFixed(1) + ' ' + m.unit;
    };
    var {{ this.get_name() }}_colour = function(f) {
        var m = {{ this.get_name() }}_meta[{{ this.get_name() }}_sel], x = f.properties.v[{{ this.get_name() }}_sel];
        if (x === null) { return {{ this.missing }}; }
        var i = 0;
        while (i < m.edges.length - 2 && x >= m.edges[i + 1]) { i++; }
        return m.colours[i];
    };
    var {{ this.get_name() }}_style = function(f) {
        return {fillColor: {{ this.get_name() }}_colour(f), fillOpacity: {{ this.opacity }}, color: 'white', weight: 0.4};
    };
    var {{ this.get_name() }} = L.geoJSON({{ this.data }}, {
        style: {{ this.get_name() }}_style,
        onEachFeature: function(f, lyr) {
            lyr.bindTooltip(function() {
                var meta = {{ this.get_name() }}_meta, k = {{ this.get_name() }}_sel, p = f.properties;
                var rows = meta.map(function(m, i) {
                    return '<tr' + (i === k ? ' style="font-weight:bold"' : '') + '><td style="padding-right:8px">' + m.label +
                           '</td><td style="text-align:right">' + {{ this.get_name() }}_fmt(m, p.v[i]) + '</td></tr>';
                }).join('');
                var note = p.p < {{ this.min_persons }} ? '<br><i>Fewer than {{ this.min_persons }} residents: no data shown</i>' : '';
                return '<b>' + p.n + '</b><br>' + p.d + ' district<br>' + Math.round(p.p).toLocaleString('en-AU') +
                       ' residents (2021)' + note + '<br><b>' + meta[k].label + ': ' + {{ this.get_name() }}_fmt(meta[k], p.v[k]) +
                       '</b><table style="font-size:10px;margin-top:4px;border-collapse:collapse">' + rows + '</table>';
            }, {sticky: true});
        }
    });
    {{ this.get_name() }}.addTo({{ this._parent.get_name() }});
    (function() {
        var map = {{ this._parent.get_name() }}, lyr = {{ this.get_name() }}, meta = {{ this.get_name() }}_meta;
        var ctl = L.control({position: 'bottomleft'});
        ctl.onAdd = function() {
            var div = L.DomUtil.create('div', 'leaflet-bar');
            div.style.background = 'white'; div.style.padding = '6px 8px'; div.style.fontSize = '12px';
            var opts = meta.map(function(m, i) {
                return '<option value="' + i + '"' + (i === {{ this.initial }} ? ' selected' : '') + '>' + m.label + '</option>'; }).join('');
            div.innerHTML = '<b>Census 2021 by booth catchment</b><br><select class="demog-select" style="font-size:12px;margin:4px 0">' +
                            opts + '</select><div class="demog-legend"></div>';
            var leg = div.querySelector('.demog-legend');
            leg.innerHTML = meta[{{ this.initial }}].legend;
            L.DomEvent.disableClickPropagation(div);
            L.DomEvent.disableScrollPropagation(div);
            div.querySelector('select').onchange = function(e) {
                {{ this.get_name() }}_sel = parseInt(e.target.value, 10);
                lyr.setStyle({{ this.get_name() }}_style);
                leg.innerHTML = meta[{{ this.get_name() }}_sel].legend;
            };
            return div;
        };
        ctl.addTo(map);
    })();
    {% endmacro %}
    """)

    def __init__(self, geojson, meta, initial, name, opacity=0.75, missing=DEMOG_MISSING_COLOUR,
                 min_persons=DEMOG_MIN_PERSONS):
        super().__init__(name=name, overlay=True, control=True, show=True)
        self._name = 'DemogChoropleth'
        self.data, self.meta, self.initial = json.dumps(geojson, separators=(',', ':')), json.dumps(meta), initial
        self.opacity, self.missing, self.min_persons = opacity, json.dumps(missing), min_persons


class DrillData(MacroElement):
    """Booth/EVC points per district and their Voronoi cells, stored once on the map for the DistrictDrill layers."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    {{ this._parent.get_name() }}._drill = {pts: {{ this.pts }}, cells: {{ this.cells }}};
    {% endmacro %}
    """)

    def __init__(self, pts, cells):
        super().__init__()
        self._name = 'DrillData'
        self.pts, self.cells = json.dumps(pts), json.dumps(cells)


class DistrictDrill(folium.map.Layer):
    """Districts in one fill colour (one legend layer), bar chart on hover. Clicking a district zooms to it, fades its
    fill and shows every booth and EVC that counted for it, coloured by its own leading party (EVCs larger, dark ring).
    Hover a point for its bars; click it to draw its Voronoi area. Clicking the map clears everything."""
    _template = Template("""
    {% macro script(this, kwargs) %}
    var {{ this.get_name() }} = L.geoJSON({{ this.data }}, {
        style: function(f) { return {fillColor: {{ this.colour }}, fillOpacity: {{ this.opacity }}, color: 'white', weight: 0.8}; },
        onEachFeature: function(f, lyr) {
            lyr.bindTooltip(f.properties.t, {sticky: true});
            lyr.on('click', function(e) {
                L.DomEvent.stopPropagation(e);
                var m = {{ this._parent.get_name() }}, D = m._drill;
                if (!D.ptsLayer) {
                    D.vor = L.featureGroup().addTo(m);
                    D.ptsLayer = L.featureGroup().addTo(m);
                    D.reset = function() {
                        D.vor.clearLayers(); D.ptsLayer.clearLayers();
                        if (D.sel) { D.sel.setStyle({fillOpacity: D.sel._op, color: 'white', weight: 0.8}); D.sel = null; }
                    };
                    m.on('click', D.reset);
                }
                D.reset();
                lyr._op = {{ this.opacity }};
                lyr.setStyle({fillOpacity: 0.12, color: {{ this.highlight }}, weight: 2.5});
                D.sel = lyr;
                m.fitBounds(lyr.getBounds(), {padding: [20, 20]});
                (D.pts[f.properties.k] || []).forEach(function(p) {
                    L.circleMarker(p.ll, {radius: p.e ? 6 : 4, color: p.e ? {{ this.highlight }} : 'white', weight: p.e ? 2 : 1,
                                          fill: true, fillColor: p.c, fillOpacity: 0.95})
                     .bindTooltip(p.t)
                     .on('click', function(ev) {
                         L.DomEvent.stopPropagation(ev);
                         D.vor.clearLayers();
                         L.geoJSON(D.cells[p.v], {interactive: false, style: {color: {{ this.vor_colour }}, weight: 2.5,
                                   fill: true, fillColor: {{ this.vor_colour }}, fillOpacity: 0.12}}).addTo(D.vor);
                     })
                     .addTo(D.ptsLayer);
                });
            });
        }
    });
    {{ this.get_name() }}.addTo({{ this._parent.get_name() }});
    {% endmacro %}
    """)

    def __init__(self, geojson, colour, name, opacity=0.55, highlight=COM['grey'][800], vor_colour=PRIMARY):
        super().__init__(name=name, overlay=True, control=True, show=True)
        self._name = 'DistrictDrill'
        self.data = json.dumps(geojson)
        self.colour, self.highlight, self.vor_colour = json.dumps(colour), json.dumps(highlight), json.dumps(vor_colour)
        self.opacity = opacity


# ----------------------------------------------------------------------------------------------------------------------
# Preference distribution (VEC): run-off per district, cross-checked against the VEC result
# ----------------------------------------------------------------------------------------------------------------------
def preference_runoffs(dop_dir):
    """Full preferential count for every district, from first preferences and the VEC's transfers.

    At each count the candidate with the fewest votes is excluded and their ballot papers are handed on as the VEC
    distributed them, until two candidates remain. Checked against the VEC at every step: the VEC must have excluded
    that same candidate (or one tied with them), the papers moved must equal their total, the running totals must match
    the VEC's progressive totals, and the winner and winning party must match the VEC's declared result.
    Returns {district: dict(...)} and stops the build on any mismatch."""
    counts = pd.read_csv(os.path.join(dop_dir, DOP_FILES['counts']))
    flows = pd.read_csv(os.path.join(dop_dir, DOP_FILES['flows']))
    summary = pd.read_csv(os.path.join(dop_dir, DOP_FILES['summary'])).set_index('electorate')
    out = {}
    for d, g in counts.groupby('electorate'):
        first = g[g.row_type == 'first_preferences'].set_index('candidate')
        totals = first.votes.astype(int).to_dict()
        code = first.party_code.to_dict()
        formal = int(first.row_total.iloc[0])
        f = flows[flows.electorate == d]
        remaining, order, transfers, majority_count = list(first.index), [], {}, None
        for c in range(1, int(f['count'].max()) + 1):
            if majority_count is None and max(totals[x] for x in remaining) * 2 > formal:
                majority_count = c - 1
            lowest = min(totals[x] for x in remaining)
            step = f[f['count'] == c]
            out_cand = step.from_candidate.iloc[0]
            assert totals[out_cand] == lowest, f'{d} count {c}: VEC excluded {out_cand} ({totals[out_cand]}) not the lowest ({lowest})'
            assert int(step.ballot_papers.iloc[0]) == totals[out_cand], f'{d} count {c}: papers moved != total'
            remaining.remove(out_cand)
            order.append(out_cand)
            transfers[out_cand] = {r.to_candidate: int(r.votes) for r in step.itertuples()}
            for to, v in transfers[out_cand].items():
                totals[to] += v
            totals[out_cand] = 0
            vec_tot = g[(g['count'] == c) & g.row_type.isin(['progressive_total', 'final_total'])]
            assert all(totals[r.candidate] == int(r.votes) for r in vec_tot.itertuples()), f'{d} count {c}: totals differ'
        if majority_count is None:
            majority_count = len(order)
        assert len(remaining) == 2, f'{d}: {len(remaining)} candidates left'
        winner, runner_up = sorted(remaining, key=lambda x: -totals[x])
        s = summary.loc[d]
        assert winner == s.elected and code[winner] == s.elected_code, \
            f'{d}: run-off winner {winner} ({code[winner]}) but VEC declared {s.elected} ({s.elected_code})'
        out[d] = dict(formal=formal, first=first.votes.astype(int).to_dict(), code=code, order=order, transfers=transfers,
                      winner=winner, runner_up=runner_up, final={x: totals[x] for x in remaining},
                      majority_count=majority_count, vec_elected=s.elected, vec_party=s.elected_code)
    return out


def pref_colour(code):
    """Party colour for a preference-distribution label; independents (labelled by surname) get the IND colour."""
    return party_colour(code if re.fullmatch(r'[A-Z]+', code) else 'IND')


def preference_grid_html(r):
    """Hover heat map: one row per excluded candidate (in exclusion order), one column per candidate; each cell is the %
    of that row's transferred ballot papers that went to the column. Darker = a bigger share."""
    cols = [r['winner'], r['runner_up']] + r['order'][::-1]
    gone = {}   # candidate -> exclusion step (columns excluded before a row's step can't receive)
    for i, c in enumerate(r['order']):
        gone[c] = i
    cell = 'padding:2px 4px;text-align:right;min-width:30px;white-space:nowrap'
    head = ''.join(f'<th style="padding:2px 4px;font-weight:bold;color:{pref_colour(r["code"][c])}">'
                   f'{html.escape(r["code"][c])}</th>' for c in cols)
    body = ''
    for i, src in enumerate(r['order']):
        sent = sum(r['transfers'][src].values())
        tds = ''
        for c in cols:
            if c == src:
                tds += f'<td style="{cell};color:{COM["grey"][300]}">&ndash;</td>'
            elif c in gone and gone[c] < i:
                tds += f'<td style="{cell}"></td>'
            else:
                s = r['transfers'][src].get(c, 0) / sent if sent else 0
                ink = 'white' if s >= 0.5 else COM['grey'][800]
                tds += f'<td style="{cell};background:{mix_white(PRIMARY, s)};color:{ink}">{s:.0%}</td>'
        body += (f'<tr><th style="padding:2px 6px 2px 0;text-align:left;white-space:nowrap">'
                 f'<span style="color:{pref_colour(r["code"][src])}">{html.escape(r["code"][src])}</span>'
                 f' <span style="font-weight:normal;color:{COM["grey"][400]}">{sent:,}</span></th>{tds}</tr>')
    # Bottom rows: the runner-up, then the winner. Neither is excluded, so each gets 100% in their own column,
    # labelled with their first preferences.
    for k, c0 in enumerate([r['runner_up'], r['winner']]):
        tds = ''.join(f'<td style="{cell};background:{mix_white(PRIMARY, 1)};color:white">100%</td>' if c == c0
                      else f'<td style="{cell}"></td>' for c in cols)
        line = f' style="border-top:1px solid {COM["grey"][300]}"' if k == 0 else ''
        body += (f'<tr{line}><th style="padding:2px 6px 2px 0;text-align:left;white-space:nowrap">'
                 f'<span style="color:{pref_colour(r["code"][c0])}">{html.escape(r["code"][c0])}</span>'
                 f' <span style="font-weight:normal;color:{COM["grey"][400]}">{r["first"][c0]:,} primary</span></th>{tds}</tr>')
    return (f'<table style="font-size:10px;margin-top:6px;border-collapse:collapse">'
            f'<tr><th style="padding:2px 6px 2px 0;text-align:left;font-weight:normal;color:{COM["grey"][400]}">'
            f'From (ballots) &darr; / to &rarr;</th>{head}</tr>{body}</table>')


def preference_tooltip(d, r):
    w, l, formal = r['winner'], r['runner_up'], r['formal']
    fw = max(r['first'], key=r['first'].get)
    name = lambda c: html.escape(c.split(',')[0].title())
    behind = (f'<br>Trailed on first preferences: {html.escape(r["code"][fw])} led with {r["first"][fw] / formal:.1%}'
              if fw != w else '')
    return (f'<b>{html.escape(d)}</b> district: <b style="color:{pref_colour(r["code"][w])}">{html.escape(r["code"][w])}</b> wins after preferences'
            f'<br>{name(w)} ({html.escape(r["code"][w])}) {r["final"][w]:,} ({r["final"][w] / formal:.1%}) v '
            f'{name(l)} ({html.escape(r["code"][l])}) {r["final"][l]:,} ({r["final"][l] / formal:.1%}); '
            f'margin {r["final"][w] - r["final"][l]:,} votes'
            f'<br>First preferences: {name(w)} {r["first"][w] / formal:.1%}' + behind +
            f'<br><span style="color:{COM["grey"][400]}">Matches the VEC declared result ({name(r["vec_elected"])}, {html.escape(r["vec_party"])})</span>'
            + preference_grid_html(r) +
            f'<span style="font-size:10px;color:{COM["grey"][400]}">Each row: where that candidate\'s ballot papers went when '
            f'they were excluded<br>(later rows include preferences they had received). Bottom rows: the final two and their '
            f'first preferences</span>')


# ----------------------------------------------------------------------------------------------------------------------
# Census 2021 demographics by election-day booth catchment (Step 10)
# ----------------------------------------------------------------------------------------------------------------------
def booth_catchments(df_results, gdf_districts):
    """Election-day booths (no EVCs, at least DEMOG_MIN_VOTES formal votes), one row per (electorate_code, booth_id),
    and their catchments: a Voronoi of each district's own booths, clipped to that district. Booths at the same spot in
    a district share one catchment; a booth outside the district it serves is moved to the nearest point just inside it
    (for the Voronoi only). Returns (booths, catchments), both in VICGRID; booths.catchment_id indexes catchments."""
    b = df_results.drop_duplicates(['electorate_code', 'booth_id'])[
        ['electorate_code', 'electorate', 'booth_id', 'booth', 'lat', 'lon', 'booth_total_votes']].copy()
    n_all, n_evc = len(b), b.booth.str.contains(r'\bEVC\b', regex=True).sum()
    b = b[~b.booth.str.contains(r'\bEVC\b', regex=True)]
    n_small = (b.booth_total_votes.fillna(0) < DEMOG_MIN_VOTES).sum()
    b = b[b.booth_total_votes.fillna(0) >= DEMOG_MIN_VOTES].reset_index(drop=True)
    b = gpd.GeoDataFrame(b, geometry=gpd.points_from_xy(b.lon, b.lat), crs=WGS84).to_crs(VICGRID)
    dist_geom = gdf_districts.set_index(gdf_districts.DISTRICT.str.upper()).geometry.make_valid()
    assert set(b.electorate.str.upper()) <= set(dist_geom.index)

    cells, moved = [], 0
    b['catchment_id'] = -1
    for d, g in b.groupby(b.electorate.str.upper()):
        poly = dist_geom[d]
        inner = None
        pts = []
        for p in g.geometry:
            if not poly.contains(p):
                inner = poly.buffer(-5) if inner is None else inner
                p = shapely.ops.nearest_points(inner, p)[0]
                moved += 1
            pts.append(p)
        key = pd.Series([(round(p.x, 1), round(p.y, 1)) for p in pts], index=g.index)
        locs = list(dict.fromkeys(key))   # unique locations, in order
        if len(locs) == 1:
            vor = [poly]
        else:
            vor = list(voronoi_polygons(MultiPoint(locs), extend_to=poly.envelope.buffer(10_000), ordered=True).geoms)
            assert len(vor) == len(locs)
        start = len(cells)
        for loc, cell in zip(locs, vor):
            c = cell.intersection(poly)
            assert not c.is_empty and c.distance(shapely.Point(loc)) < 1, d   # holds its own booth
            cells.append({'district': d, 'geometry': c})
        b.loc[g.index, 'catchment_id'] = [start + locs.index(k) for k in key]
        # The district's catchments cover it, with no overlaps
        area = poly.area
        parts = [c['geometry'] for c in cells[start:]]
        assert abs(sum(p.area for p in parts) - area) / area < DEMOG_AREA_TOL, f'{d}: catchments do not cover the district'
        assert abs(shapely.union_all(parts).area - area) / area < DEMOG_AREA_TOL, f'{d}: catchments overlap'
    catchments = gpd.GeoDataFrame(cells, geometry='geometry', crs=VICGRID)
    assert (b.catchment_id >= 0).all() and b.catchment_id.isin(catchments.index).all()   # every booth has a catchment
    log(f'Step 10 booths: {n_all:,} booth rows; {n_evc} EVC rows and {n_small} booths under {DEMOG_MIN_VOTES} formal '
        f'votes left out; {len(b):,} election-day booths in {len(catchments):,} catchments '
        f'({moved} booths outside their district moved just inside it for the Voronoi)')
    return b, catchments


def allocate_census(catchments, census_dir):
    """Census 2021 counts per catchment. Each mesh block goes to the catchment holding its point; each SA1's counts are
    split across catchments in proportion to its mesh block persons (dwellings for dwelling-based variables), then
    numerators and denominators are added up per catchment and divided. Medians: person-weighted mean of the SA1
    medians. Returns (per-catchment DataFrame, variables DataFrame, Victorian persons total)."""
    var_def = pd.read_csv(os.path.join(census_dir, CENSUS_FILES['vars']))
    sa1 = pd.read_csv(os.path.join(census_dir, CENSUS_FILES['sa1']), dtype={'SA1_CODE_2021': str}).set_index('SA1_CODE_2021')
    mb = pd.read_csv(os.path.join(census_dir, CENSUS_FILES['mb']), dtype={'MB_CODE_2021': str, 'SA1_CODE_2021': str})
    vic_persons = mb.persons.sum()

    # Mesh block -> catchment (point in polygon; points just outside every district, e.g. on the coast, go to the nearest)
    pts = mb[mb.x.notna()]
    pts = gpd.GeoDataFrame(pts, geometry=gpd.points_from_xy(pts.x, pts.y), crs=VICGRID)
    hit = gpd.sjoin(pts, catchments[['geometry']], predicate='intersects', how='left')
    hit = hit[~hit.index.duplicated()]
    off = hit.index_right.isna()
    if off.any():
        near = gpd.sjoin_nearest(pts[off], catchments[['geometry']], how='left')
        hit.loc[off, 'index_right'] = near[~near.index.duplicated()].index_right
    mb = mb.join(hit.index_right.rename('catchment_id')).dropna(subset=['catchment_id'])
    mb['catchment_id'] = mb.catchment_id.astype(int)

    # SA1 -> catchment weights: share of the SA1's mesh block persons (or dwellings) in each catchment; an SA1 with
    # none falls back to the other count, then to an equal split over its mesh blocks
    def weights(first, second):
        g = mb.groupby('SA1_CODE_2021')
        w = mb[first].where(g[first].transform('sum') > 0, mb[second])
        w = w.where(w.groupby(mb.SA1_CODE_2021).transform('sum') > 0, 1.0)
        w = w / w.groupby(mb.SA1_CODE_2021).transform('sum')
        return mb.assign(w=w).groupby(['SA1_CODE_2021', 'catchment_id'], as_index=False).w.sum()
    w = {'persons': weights('persons', 'dwellings'), 'dwellings': weights('dwellings', 'persons')}
    assert all(abs(x.groupby('SA1_CODE_2021').w.sum() - 1).max() < 1e-9 for x in w.values())

    out = mb.groupby('catchment_id')[['persons', 'dwellings']].sum().reindex(catchments.index, fill_value=0)
    pw = mb.groupby(['SA1_CODE_2021', 'catchment_id'], as_index=False).persons.sum()   # median weights
    for v in var_def.itertuples():
        if v.type == 'share':
            a = w[v.basis].join(sa1[[f'{v.variable}_num', f'{v.variable}_den']], on='SA1_CODE_2021')
            for part in ('num', 'den'):
                col = f'{v.variable}_{part}'
                out[col] = (a[col] * a.w).groupby(a.catchment_id).sum().reindex(out.index, fill_value=0)
            out[v.variable] = out[f'{v.variable}_num'] / out[f'{v.variable}_den'].where(out[f'{v.variable}_den'] > 0)
        else:
            a = pw.join(sa1[v.variable], on='SA1_CODE_2021').dropna(subset=[v.variable])
            out[f'{v.variable}_weight'] = a.groupby('catchment_id').persons.sum().reindex(out.index, fill_value=0)
            out[v.variable] = ((a[v.variable] * a.persons).groupby(a.catchment_id).sum().reindex(out.index)
                               / out[f'{v.variable}_weight'].where(out[f'{v.variable}_weight'] > 0))
    few = out.persons < DEMOG_MIN_PERSONS
    out.loc[few, list(var_def.variable)] = float('nan')   # too few residents: missing, not 0
    shares = out[var_def.variable[var_def.type == 'share']]
    assert ((shares >= 0) & (shares <= 1) | shares.isna()).all().all()
    return out, var_def, vic_persons


def demog_breaks(values, k=DEMOG_CLASSES):
    """Quantile class edges (k classes, fewer if values repeat) of the non-missing values."""
    v = values.dropna()
    edges = sorted(set(v.quantile([i / k for i in range(k + 1)]).round(6)))
    return edges if len(edges) > 1 else [edges[0], edges[0] + 1e-6]


def demog_fmt(x, unit):
    if unit == '%':
        return f'{x * 100:.1f}%'
    if unit == '$/week':
        return f'${x:,.0f}'
    return f'{x:.1f}'


# ----------------------------------------------------------------------------------------------------------------------
# Build the dashboard (notebook cells Q1 to 'Export: HTML dashboard')
# ----------------------------------------------------------------------------------------------------------------------
def build_dashboard(data_dir, district_shp, dop_dir, census_dir, demog_out=None, include_evc=False):
    """Return the full (unencrypted) dashboard HTML: one folium map per tab. Also writes the Step 10 booth
    demographics CSV to the data folder (and to demog_out, if given)."""
    # --- Load data -----------------------------------------------------------------------------------------------
    df_results = pd.read_csv(os.path.join(data_dir, RESULTS_FILE))
    log(f'Results: {len(df_results):,} rows, {df_results.booth_id.nunique():,} booths, '
        f'{df_results.electorate_code.nunique()} electorates')
    df_sources = pd.read_csv(os.path.join(data_dir, SOURCES_FILE))
    log(f'Count status: {len(df_sources):,} electorates; {df_sources.in_doubt.sum()} in doubt; '
        f'{df_sources.counted_pct.min():.1f}-{df_sources.counted_pct.max():.1f}% counted; '
        f'last update {df_sources.abc_updated.max()}')
    gdf_districts = gpd.read_file(district_shp)[['DISTRICTC', 'DISTRICT', 'REGION', 'geometry']].to_crs(VICGRID)
    log(f'Districts: {len(gdf_districts):,}')

    # --- District outlines and map helpers ---------------------------------------------------------------------------
    # Simplify AFTER merging, never district by district (that leaves sliver gaps/overlaps).
    gdf_districts['district_label'] = gdf_districts.DISTRICT.str.title()
    state_outline = gdf_districts.union_all().simplify(100)   # Victoria outline (VICGRID), used to clip Voronoi cells
    assert state_outline.is_valid and sum(len(p.interiors) for p in state_outline.geoms) == 0   # no sliver holes
    district_edges = shapely.simplify(shapely.line_merge(shapely.union_all(gdf_districts.boundary.values)), 100)
    districts_geojson = gpd.GeoSeries([district_edges], crs=VICGRID).to_crs(WGS84).to_json()
    elec_status = df_sources.set_index('electorate')[['counted_pct', 'in_doubt']]

    def add_district_outlines(m):
        folium.GeoJson(districts_geojson, interactive=False, name=swatch(COM['grey'][600], 'line') + 'Assembly districts',
                       style_function=lambda f: {'color': COM['grey'][600], 'weight': 1.2, 'fill': False}).add_to(m)

    def count_note(district):
        s = elec_status.loc[district]
        return f' <span style="color:{COM["grey"][400]}">({s.counted_pct:.0f}% counted{", in doubt" if s.in_doubt else ""})</span>'

    def booth_tooltip(r):
        served = '<br>'.join(f'{html.escape(b)} booth, counted for {html.escape(d)}{count_note(d)}'
                             for b, d in zip(r.booth_list, r.district_list))
        note = '' if r.has_results else '<br><i>Not yet reported in the ABC results</i>'
        return (f'<b>{html.escape(r.booth_list[0])}</b><br>Located in <b>{html.escape(r.located_district)}</b> district'
                f'<br>{served}{note}')

    # --- Booth locations (election-day booths; joint booths collapsed to one point per location) ---------------------
    booths = (df_results.drop_duplicates('booth_id')
              [['booth_id', 'booth', 'electorate_code', 'electorate', 'lat', 'lon', 'booth_total_votes']]
              .rename(columns={'lat': 'latitude', 'lon': 'longitude'}))
    booths['is_evc'] = booths.booth.str.contains(r'\bEVC\b', regex=True)
    log(f'{booths.is_evc.sum()} early vote centres {"included" if include_evc else "excluded"} from the booth maps')
    if not include_evc:
        booths = booths[~booths.is_evc]
    booths['has_results'] = booths.booth_total_votes.fillna(0) > 0   # False = not yet reported (kept, grey)
    assert set(booths.electorate.str.upper()) <= set(gdf_districts.DISTRICT.str.upper()), \
        set(booths.electorate.str.upper()) - set(gdf_districts.DISTRICT.str.upper())

    booth_locs = (booths.groupby(['latitude', 'longitude'], as_index=False)
                  .agg(booth_list=('booth', list), district_list=('electorate', list),
                       n_booths=('booth_id', 'size'), has_results=('has_results', 'any')))
    booth_locs = gpd.GeoDataFrame(booth_locs, crs=WGS84,
                                  geometry=gpd.points_from_xy(booth_locs.longitude, booth_locs.latitude)).to_crs(VICGRID)
    booth_locs = (gpd.sjoin_nearest(booth_locs, gdf_districts[['district_label', 'geometry']], how='left')
                  .drop_duplicates(['latitude', 'longitude'])
                  .drop(columns='index_right').rename(columns={'district_label': 'located_district'}).reset_index(drop=True))
    assert booth_locs.located_district.notna().all()
    log(f'{len(booths):,} booths at {len(booth_locs):,} locations; {(~booths.has_results).sum()} booths not yet reported')

    # --- Voronoi cells (one per booth location, clipped to Victoria) -------------------------------------------------
    vor = voronoi_polygons(MultiPoint(list(booth_locs.geometry)), extend_to=state_outline.envelope.buffer(50_000))
    cells = gpd.GeoDataFrame(geometry=list(vor.geoms), crs=VICGRID)
    match = gpd.sjoin(booth_locs[['geometry']].reset_index(names='loc_idx'), cells, predicate='within')
    assert len(match) == len(booth_locs) == len(cells) and match.index_right.is_unique and match.loc_idx.is_unique
    booth_cells = gpd.GeoDataFrame(
        booth_locs.drop(columns='geometry'),
        geometry=cells.geometry.loc[match.set_index('loc_idx').sort_index().index_right].values, crs=VICGRID)
    booth_cells['geometry'] = booth_cells.intersection(state_outline)
    assert not booth_cells.is_empty.any()
    assert abs(booth_cells.area.sum() - state_outline.area) / state_outline.area < 1e-6
    assert sum(len(p.interiors) for g in booth_cells.geometry for p in getattr(g, 'geoms', [g])) == 0

    # --- Primary vote by party by booth location (independents grouped as IND) ----------------------------------------
    res = df_results[df_results.booth_id.isin(booths.booth_id) & df_results.pct.notna()].copy()
    is_code = res.party.str.fullmatch(r'[A-Z]+') | (res.party == OTHERS)
    res['party_code'] = res.party.where(is_code, 'IND')
    assert not res.duplicated(['booth_id', 'party_code']).any()   # at most one independent in any booth's top 5
    res['votes'] = res.pct / 100 * res.booth_total_votes

    loc_key = booth_locs[['latitude', 'longitude']].reset_index(names='loc_id')
    booth_loc_id = booths[['booth_id', 'latitude', 'longitude']].merge(loc_key, on=['latitude', 'longitude'])
    assert len(booth_loc_id) == len(booths)
    df_loc_party = (res.merge(booth_loc_id[['booth_id', 'loc_id']], on='booth_id')
                    .groupby(['loc_id', 'party_code'], as_index=False).votes.sum())
    df_loc_party['share'] = df_loc_party.votes / df_loc_party.groupby('loc_id').votes.transform('sum')
    assert (df_loc_party.groupby('loc_id').share.sum().sub(1).abs() < 1e-9).all()
    assert set(df_loc_party.loc_id) == set(booth_locs.index[booth_locs.has_results])

    loc_bars = {loc: party_bars_html(g) for loc, g in df_loc_party.groupby('loc_id')}

    def booth_bar_tooltip(r):
        return booth_tooltip(r) + loc_bars.get(r.Index, '')

    # --- Step 5: leading party by booth (ties go to the party the ABC lists first) ------------------------------------
    ranked = (df_loc_party[df_loc_party.party_code != OTHERS]
              .sort_values(['loc_id', 'votes'], ascending=[True, False], kind='stable'))
    loc_lead = ranked.groupby('loc_id').head(1).set_index('loc_id').party_code
    assert booth_cells.index.equals(booth_locs.index)
    cells_lead = booth_cells[['geometry']].assign(lead=loc_lead.reindex(booth_cells.index).fillna('No results'),
                                                  t=[booth_bar_tooltip(r) for r in booth_locs.itertuples()])
    lead_counts = loc_lead.value_counts()
    lead_cells_geojson = {p: cells_lead[cells_lead.lead == p][['t', 'geometry']].to_crs(WGS84).to_json()
                          for p in list(lead_counts.index) + ['No results'] if (cells_lead.lead == p).any()}
    assert sum((cells_lead.lead == p).sum() for p in lead_cells_geojson) == len(booth_cells)
    log(f'Step 5 booth locations by leading party: {lead_counts.to_dict()} | not yet reported: '
        f'{(cells_lead.lead == "No results").sum()}')

    m5 = new_map()
    for p, gj in lead_cells_geojson.items():
        colour = NO_RESULTS_COLOUR if p == 'No results' else PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR)
        label = 'Not yet reported' if p == 'No results' else f'{p} leads ({lead_counts[p]:,} booths)'
        HoverCells(gj, colour, name=swatch(colour, 'box') + label, opacity=CELL_FILL_OPACITY).add_to(m5)
    add_district_outlines(m5)
    CompactPoints(booth_locs, None, [3] * len(booth_locs), [COM['grey'][700]] * len(booth_locs), interactive=False,
                  stroke=COM['grey'][700], weight=1.2, fill_opacity=0,
                  name=swatch(COM['grey'][700], 'ring') + 'Polling booths').add_to(m5)
    DistrictZoom(gdf_districts).add_to(m5)
    finish_map(m5)

    # --- Step 6: party primary vote share choropleth -----------------------------------------------------------------
    party_dots = (df_loc_party.assign(party_code=df_loc_party.party_code.where(df_loc_party.party_code.isin(SELECT_PARTIES), 'Other'))
                  .groupby(['loc_id', 'party_code'], as_index=False).agg(votes=('votes', 'sum'), share=('share', 'sum')))
    assert abs(party_dots.votes.sum() - df_loc_party.votes.sum()) < 1e-6
    assert (party_dots.groupby('loc_id').share.sum().sub(1).abs() < 1e-9).all()
    party_ramps = {p: [mix_white(PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR), t) for t in RAMP_MIX] for p in SELECT_ORDER}
    party_dots['share_class'] = pd.cut(party_dots.share, SHARE_EDGES, right=False, labels=False)
    assert party_dots.share_class.notna().all()

    share_wide = party_dots.pivot(index='loc_id', columns='party_code', values='share').reindex(columns=SELECT_ORDER)
    class_wide = party_dots.pivot(index='loc_id', columns='party_code', values='share_class').reindex(columns=SELECT_ORDER)
    choro_features = []
    for loc, geom in booth_cells.to_crs(WGS84).geometry.items():
        has = booth_locs.at[loc, 'has_results']
        s = {p: (None if (not has or pd.isna(share_wide.at[loc, p])) else round(float(share_wide.at[loc, p]), 4))
             for p in SELECT_ORDER}
        c = {p: (NO_RESULTS_COLOUR if not has else NOT_STOOD_COLOUR if s[p] is None
                 else party_ramps[p][int(class_wide.at[loc, p])]) for p in SELECT_ORDER}
        choro_features.append({'type': 'Feature', 'geometry': shapely.geometry.mapping(geom),
                               'properties': {'n': html.escape(booth_locs.at[loc, 'booth_list'][0]),
                                              'd': html.escape(booth_locs.at[loc, 'located_district']),
                                              'nr': int(not has), 's': s, 'c': c,
                                              'b': loc_bars.get(loc, '')}})
    choro_geojson = {'type': 'FeatureCollection', 'features': choro_features}
    party_legends = {p: ''.join(f'{swatch(col, "box")}{lab}<br>' for col, lab in zip(party_ramps[p], SHARE_LABELS))
                        + f'{swatch(NOT_STOOD_COLOUR, "box")}Not in booth\'s top 5<br>{swatch(NO_RESULTS_COLOUR, "box")}Not yet reported'
                     for p in SELECT_ORDER}

    m6 = new_map()
    PartyChoropleth(choro_geojson, party_legends, INITIAL_PARTY, opacity=CHORO_OPACITY,
                    name=swatch(PARTY_COLOURS['ALP'], 'box') + 'Party share by booth area (choose party below)').add_to(m6)
    add_district_outlines(m6)
    CompactPoints(booth_locs, [booth_bar_tooltip(r) for r in booth_locs.itertuples()], [2] * len(booth_locs),
                  [COM['grey'][700]] * len(booth_locs), stroke=COM['grey'][700], weight=1.2, fill_opacity=0,
                  name=swatch(COM['grey'][700], 'ring') + 'All polling booths (hover for results)').add_to(m6)
    DistrictZoom(gdf_districts).add_to(m6)
    finish_map(m6)
    log(f'Step 6: {len(choro_features):,} cells')

    # --- Step 7: early vote centres (site totals = all electorates the EVC counted for) -------------------------------
    evc_rows = (df_results[df_results.booth.str.contains(r'\bEVC\b', regex=True)]
                .rename(columns={'lat': 'latitude', 'lon': 'longitude'}).copy())
    assert evc_rows.pct.notna().all()
    is_code_evc = evc_rows.party.str.fullmatch(r'[A-Z]+') | (evc_rows.party == OTHERS)
    evc_rows['party_code'] = evc_rows.party.where(is_code_evc, 'IND')
    evc_rows['votes'] = evc_rows.pct / 100 * evc_rows.booth_total_votes

    evc_locs = (evc_rows.drop_duplicates('booth_id').groupby(['latitude', 'longitude'], as_index=False)
                .agg(booth_list=('booth', list), district_list=('electorate', list), n_booths=('booth_id', 'size'),
                     site_votes=('booth_total_votes', 'sum')))
    evc_locs['has_results'] = True
    evc_locs = gpd.GeoDataFrame(evc_locs, crs=WGS84,
                                geometry=gpd.points_from_xy(evc_locs.longitude, evc_locs.latitude)).to_crs(VICGRID)
    evc_locs = (gpd.sjoin_nearest(evc_locs, gdf_districts[['district_label', 'geometry']], how='left')
                .drop_duplicates(['latitude', 'longitude']).drop(columns='index_right')
                .rename(columns={'district_label': 'located_district'}).reset_index(drop=True))
    evc_rows = evc_rows.merge(evc_locs[['latitude', 'longitude']].reset_index(names='site_id'), on=['latitude', 'longitude'])

    evc_site_party = evc_rows.groupby(['site_id', 'party_code'], as_index=False).votes.sum()
    evc_site_party['share'] = evc_site_party.votes / evc_site_party.groupby('site_id').votes.transform('sum')
    evc_ranked = (evc_site_party[evc_site_party.party_code != OTHERS]
                  .sort_values(['site_id', 'votes'], ascending=[True, False], kind='stable'))
    evc_lead = evc_ranked.groupby('site_id').head(1).set_index('site_id').party_code.reindex(evc_locs.index)
    evc_lead_counts = evc_lead.value_counts()

    evc_elec_party = evc_rows.groupby(['site_id', 'electorate', 'party_code'], as_index=False).votes.sum()
    evc_elec_party['share'] = evc_elec_party.votes / evc_elec_party.groupby(['site_id', 'electorate']).votes.transform('sum')

    vor_evc = voronoi_polygons(MultiPoint(list(evc_locs.geometry)), extend_to=state_outline.envelope.buffer(50_000))
    cells_evc = gpd.GeoDataFrame(geometry=list(vor_evc.geoms), crs=VICGRID)
    match_evc = gpd.sjoin(evc_locs[['geometry']].reset_index(names='site_id'), cells_evc, predicate='within')
    assert len(match_evc) == len(evc_locs) == len(cells_evc) and match_evc.index_right.is_unique
    evc_cells = gpd.GeoDataFrame({'lead': evc_lead.values},
                                 geometry=cells_evc.geometry.loc[match_evc.set_index('site_id').sort_index().index_right].values,
                                 crs=VICGRID)
    evc_cells['geometry'] = evc_cells.intersection(state_outline)
    assert abs(evc_cells.area.sum() - state_outline.area) / state_outline.area < 1e-6

    district_centroids = {d.upper(): pt for d, pt in
                          gdf_districts.set_index('district_label').geometry.centroid.to_crs(WGS84).items()}
    assert set(evc_rows.electorate.str.upper()) <= set(district_centroids)

    evc_props = {}
    for r in evc_locs.itertuples():
        links = []
        for d, g in evc_elec_party[evc_elec_party.site_id == r.Index].groupby('electorate'):
            c = district_centroids[d.upper()]
            d_lead = g[g.party_code != OTHERS].sort_values('votes', ascending=False).party_code.iloc[0]
            tip = (f'<b>{html.escape(d)}</b> district (centroid){count_note(d)}<br>'
                   f'{html.escape(r.booth_list[0])}: votes counted for {html.escape(d)}' + party_bars_html(g))
            links.append({'ll': [round(c.y, 5), round(c.x, 5)], 'c': PARTY_COLOURS.get(d_lead, MINOR_PARTY_COLOUR), 't': tip})
        tip = (booth_tooltip(r) + party_bars_html(evc_site_party[evc_site_party.site_id == r.Index])
               + '<br><i>Click the area to show the districts it counted for</i>')
        evc_props[r.Index] = {'t': tip, 'k': links, 'o': [round(r.latitude, 5), round(r.longitude, 5)]}

    evc_cells_wgs = evc_cells.to_crs(WGS84)
    evc_cells_geojson = {p: {'type': 'FeatureCollection',
                             'features': [{'type': 'Feature', 'geometry': shapely.geometry.mapping(evc_cells_wgs.geometry[s]),
                                           'properties': evc_props[s]} for s in evc_cells_wgs.index[evc_cells_wgs.lead == p]]}
                         for p in evc_lead_counts.index}
    assert sum(len(g['features']) for g in evc_cells_geojson.values()) == len(evc_locs)
    log(f'Step 7: {evc_rows.booth_id.nunique()} EVC rows at {len(evc_locs)} sites; by leading party: '
        f'{evc_lead_counts.to_dict()}')

    m7 = new_map()
    for p, gj in evc_cells_geojson.items():
        colour = PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR)
        HoverCells(gj, colour, name=swatch(colour, 'box') + f'{p} leads ({evc_lead_counts[p]:,} EVC sites)',
                   opacity=CELL_FILL_OPACITY).add_to(m7)
    add_district_outlines(m7)
    CompactPoints(evc_locs, None, [4] * len(evc_locs), [COM['grey'][700]] * len(evc_locs), interactive=False,
                  stroke=COM['grey'][700], weight=1.5, fill_opacity=0,
                  name=swatch(COM['grey'][700], 'ring') + 'Early vote centres').add_to(m7)
    DistrictZoom(gdf_districts).add_to(m7)
    finish_map(m7)

    # --- Step 8: districts by leading party (election-day booths + EVCs added up) -------------------------------------
    drill_cols = ['booth_id', 'booth', 'electorate', 'latitude', 'longitude', 'party_code', 'votes']
    all_rows = pd.concat([res.rename(columns={'lat': 'latitude', 'lon': 'longitude'})[drill_cols].assign(evc=False),
                          evc_rows[drill_cols].assign(evc=True)], ignore_index=True)
    dist_party = all_rows.groupby(['electorate', 'party_code'], as_index=False).votes.sum()
    dist_party['share'] = dist_party.votes / dist_party.groupby('electorate').votes.transform('sum')
    dist_lead = (dist_party[dist_party.party_code != OTHERS].sort_values(['electorate', 'votes'], ascending=[True, False])
                 .groupby('electorate').head(1).set_index('electorate').party_code)
    dist_lead_counts = dist_lead.value_counts()
    row_totals = pd.concat([booths[['booth_id', 'booth_total_votes']],
                            evc_rows.drop_duplicates('booth_id')[['booth_id', 'booth_total_votes']]])
    assert abs(dist_party.votes.sum() / row_totals.booth_total_votes.sum() - 1) < 0.005   # ABC % sum to ~100
    assert len(dist_lead) == 88

    row_party = all_rows.groupby(['booth_id', 'party_code'], as_index=False).votes.sum()
    row_party['share'] = row_party.votes / row_party.groupby('booth_id').votes.transform('sum')
    row_bars = {b: party_bars_html(g) for b, g in row_party.groupby('booth_id')}
    row_lead = (row_party[row_party.party_code != OTHERS].sort_values(['booth_id', 'votes'], ascending=[True, False], kind='stable')
                .groupby('booth_id').head(1).set_index('booth_id').party_code)
    cell_of_booth = {**{b: f'b{l}' for b, l in booth_loc_id.set_index('booth_id').loc_id.items()},
                     **{b: f'e{s}' for b, s in evc_rows.drop_duplicates('booth_id').set_index('booth_id').site_id.items()}}

    points = pd.concat([booths[['booth_id', 'booth', 'electorate', 'latitude', 'longitude']].assign(evc=False),
                        evc_rows.drop_duplicates('booth_id')[['booth_id', 'booth', 'electorate', 'latitude', 'longitude']].assign(evc=True)])
    drill_pts = {}
    for r in points.itertuples():
        kind = 'early vote centre' if r.evc else 'election-day booth'
        tip = (f'<b>{html.escape(r.booth)}</b> ({kind})<br>Votes counted for {html.escape(r.electorate)}'
               + row_bars.get(r.booth_id, '<br><i>Not yet reported in the ABC results</i>')
               + '<br><i>Click to show its Voronoi area</i>')
        colour = PARTY_COLOURS.get(row_lead[r.booth_id], MINOR_PARTY_COLOUR) if r.booth_id in row_lead.index else NO_RESULTS_COLOUR
        drill_pts.setdefault(r.electorate.upper(), []).append(
            {'ll': [round(r.latitude, 5), round(r.longitude, 5)], 'c': colour, 't': tip, 'v': cell_of_booth[r.booth_id], 'e': int(r.evc)})
    assert sum(len(v) for v in drill_pts.values()) == len(points) == booths.booth_id.nunique() + evc_rows.booth_id.nunique()

    def _geo(g):
        return shapely.geometry.mapping(shapely.set_precision(g, 1e-5))
    cell_geoms = {f'b{i}': _geo(g) for i, g in booth_cells.to_crs(WGS84).geometry.items()}
    cell_geoms.update({f'e{i}': _geo(g) for i, g in evc_cells.to_crs(WGS84).geometry.items()})
    assert all(p['v'] in cell_geoms for v in drill_pts.values() for p in v)

    # District polygons, simplified as one coverage (shared borders stay shared: no slivers)
    gdf_dist_simple = gdf_districts[['DISTRICT', 'district_label']].copy()
    gdf_dist_simple['geometry'] = shapely.coverage_simplify(gdf_districts.geometry.values, 100)
    gdf_dist_simple = gpd.GeoDataFrame(gdf_dist_simple, geometry='geometry', crs=VICGRID).to_crs(WGS84)

    n_pts = points.groupby(points.electorate.str.upper()).evc.agg(n_evc='sum', n_all='size')
    first_rows = df_results.drop_duplicates('electorate')
    dist_name = first_rows.set_index(first_rows.electorate.str.upper()).electorate
    dist_geojson = {}
    for p in dist_lead_counts.index:
        feats = []
        for r in gdf_dist_simple[gdf_dist_simple.DISTRICT.map(dist_name).map(dist_lead) == p].itertuples():
            d = dist_name[r.DISTRICT]
            tip = (f'<b>{html.escape(d)}</b> district{count_note(d)}<br>'
                   f'{n_pts.at[r.DISTRICT, "n_all"] - n_pts.at[r.DISTRICT, "n_evc"]} election-day booths, '
                   f'{n_pts.at[r.DISTRICT, "n_evc"]} early vote centres'
                   + party_bars_html(dist_party[dist_party.electorate == d])
                   + '<br><i>Click to show its booths and early vote centres</i>')
            feats.append({'type': 'Feature', 'geometry': shapely.geometry.mapping(shapely.set_precision(r.geometry, 1e-5)),
                          'properties': {'t': tip, 'k': r.DISTRICT}})
        dist_geojson[p] = {'type': 'FeatureCollection', 'features': feats}
    assert sum(len(g['features']) for g in dist_geojson.values()) == 88
    log(f'Step 8 districts by leading primary party (booths + EVCs): {dist_lead_counts.to_dict()}')

    m8 = new_map()
    DrillData(drill_pts, cell_geoms).add_to(m8)
    for p, gj in dist_geojson.items():
        colour = PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR)
        DistrictDrill(gj, colour, name=swatch(colour, 'box') + f'{p} leads ({dist_lead_counts[p]} districts)',
                      opacity=CELL_FILL_OPACITY).add_to(m8)
    DistrictZoom(gdf_districts).add_to(m8)
    finish_map(m8)

    # --- Step 9: preference distribution (VEC): districts by run-off winner, flow heat map on hover --------------------
    runoffs = preference_runoffs(dop_dir)
    assert set(d.upper() for d in runoffs) == set(gdf_dist_simple.DISTRICT), \
        set(d.upper() for d in runoffs) ^ set(gdf_dist_simple.DISTRICT)
    by_upper = {d.upper(): d for d in runoffs}
    pref_lead = pd.Series({d: r['code'][r['winner']] for d, r in runoffs.items()})
    pref_counts = pref_lead.value_counts()
    log(f'Step 9 preference run-offs: all {len(runoffs)} match the VEC declared result; seats by winning party: '
        f'{pref_counts.to_dict()}; won from behind on first preferences: '
        f'{sum(max(r["first"], key=r["first"].get) != r["winner"] for r in runoffs.values())}')
    m9 = new_map()
    for p in pref_counts.index:
        feats = [{'type': 'Feature', 'geometry': shapely.geometry.mapping(shapely.set_precision(r.geometry, 1e-5)),
                  'properties': {'t': preference_tooltip(by_upper[r.DISTRICT], runoffs[by_upper[r.DISTRICT]])}}
                 for r in gdf_dist_simple.itertuples() if pref_lead[by_upper[r.DISTRICT]] == p]
        colour = party_colour(p)
        HoverCells({'type': 'FeatureCollection', 'features': feats}, colour,
                   name=swatch(colour, 'box') + f'{p} wins ({pref_counts[p]} districts)', opacity=0.7).add_to(m9)
    add_district_outlines(m9)
    DistrictZoom(gdf_districts).add_to(m9)
    finish_map(m9)

    # --- Step 10: Census 2021 demographics by election-day booth catchment (Voronoi within each district) -------------
    demog_booths, catchments = booth_catchments(df_results, gdf_districts)
    cstats, var_def, vic_persons = allocate_census(catchments, census_dir)
    allocated = cstats.persons.sum()
    assert abs(allocated / vic_persons - 1) < 0.005, f'Persons allocated {allocated:,} v Victoria {vic_persons:,}'
    n_missing = int((cstats.persons < DEMOG_MIN_PERSONS).sum())
    log(f'Step 10 Census 2021: {len(demog_booths):,} booths used, {len(catchments):,} catchments; '
        f'{allocated:,.0f} persons allocated ({allocated / vic_persons:.2%} of the Victorian total {vic_persons:,}); '
        f'{n_missing} catchments with fewer than {DEMOG_MIN_PERSONS} persons shown as missing')

    # Booths x demographics table (joins to the results CSV on electorate_code + booth_id)
    var_cols = []
    for v in var_def.itertuples():
        var_cols += ([v.variable, f'{v.variable}_num', f'{v.variable}_den'] if v.type == 'share'
                     else [v.variable, f'{v.variable}_weight'])
    catch_tbl = cstats.assign(catchment_area_km2=(catchments.area / 1e6).round(3))
    demog = (demog_booths.drop(columns='geometry')
             .join(catch_tbl[['catchment_area_km2', 'persons'] + var_cols], on='catchment_id')
             .assign(booths_in_catchment=lambda x: x.groupby('catchment_id').booth_id.transform('size')))
    demog = demog[['electorate_code', 'electorate', 'booth_id', 'booth', 'lat', 'lon', 'catchment_id', 'booths_in_catchment',
                   'catchment_area_km2', 'persons'] + var_cols]
    for c in var_cols:
        demog[c] = demog[c].round(5 if c in set(var_def.variable[var_def.type == 'share']) else 1)
    assert not demog.duplicated(['electorate_code', 'booth_id']).any()
    for path in dict.fromkeys(p for p in (os.path.join(data_dir, DEMOG_FILE), demog_out) if p):
        demog.to_csv(path, index=False)
        log(f'Step 10: wrote {path} ({len(demog):,} booths x {len(var_def)} variables)')

    # Map: one GeoJSON layer, every variable's value in each feature, recoloured in the browser
    names = demog_booths.groupby('catchment_id').booth.agg(lambda x: ' / '.join(dict.fromkeys(x)))
    dist_label = gdf_districts.set_index(gdf_districts.DISTRICT.str.upper()).district_label
    simple = gpd.GeoSeries(shapely.coverage_simplify(catchments.geometry.values, DEMOG_SIMPLIFY_M),
                           index=catchments.index, crs=VICGRID).to_crs(WGS84)
    ramp = [mix_white(DEMOG_HUE, t) for t in DEMOG_RAMP_MIX]
    meta = []
    for v in var_def.itertuples():
        edges = demog_breaks(cstats[v.variable])
        cols = ramp if len(edges) - 1 == len(ramp) else [ramp[round(i * (len(ramp) - 1) / max(len(edges) - 2, 1))]
                                                          for i in range(len(edges) - 1)]
        unit_lbl = '' if v.unit == '%' else f' ({v.unit})'
        legend = (f'<span style="color:{COM["grey"][400]}">{html.escape(v.label)}{html.escape(unit_lbl)}, '
                  f'quantiles of catchments</span><br>'
                  + ''.join(f'{swatch(c, "box")}{demog_fmt(lo, v.unit)} to {demog_fmt(hi, v.unit)}<br>'
                            for c, lo, hi in zip(cols, edges[:-1], edges[1:]))
                  + f'{swatch(DEMOG_MISSING_COLOUR, "box")}No data (fewer than {DEMOG_MIN_PERSONS} residents)')
        meta.append({'label': html.escape(v.label), 'unit': v.unit, 'edges': edges, 'colours': cols, 'legend': legend})
    feats = []
    for cid, geom in simple.items():
        r = cstats.loc[cid]
        vals = [None if pd.isna(r[v.variable]) else round(float(r[v.variable]), 4 if v.type == 'share' else 1)
                for v in var_def.itertuples()]
        feats.append({'type': 'Feature', 'geometry': shapely.geometry.mapping(shapely.set_precision(geom, 1e-5)),
                      'properties': {'n': html.escape(names[cid]), 'd': html.escape(dist_label[catchments.at[cid, 'district']]),
                                     'p': round(float(r.persons)), 'v': vals}})
    m10 = new_map()
    DemogChoropleth({'type': 'FeatureCollection', 'features': feats}, meta, list(var_def.variable).index(INITIAL_DEMOG),
                    name=swatch(DEMOG_HUE, 'box') + 'Census 2021 by booth catchment (choose below)').add_to(m10)
    add_district_outlines(m10)
    # District outlines coloured by the winner after preferences (Step 9 run-off), drawn just inside each district so
    # neighbours with different winners both show along a shared edge; one toggleable layer per party
    inset = gdf_districts[['DISTRICT', 'geometry']].copy()
    inset['geometry'] = inset.geometry.buffer(-DEMOG_OUTLINE_INSET_M).boundary.simplify(DEMOG_SIMPLIFY_M)
    inset['winner'] = inset.DISTRICT.map(by_upper).map(pref_lead)
    assert inset.winner.notna().all() and len(inset) == 88
    inset = inset.to_crs(WGS84)
    for p, n in inset.winner.value_counts().items():
        colour = PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR)
        gj = {'type': 'FeatureCollection', 'features': [
            {'type': 'Feature', 'properties': {},
             'geometry': shapely.geometry.mapping(shapely.set_precision(g, 1e-5))} for g in inset[inset.winner == p].geometry]}
        folium.GeoJson(gj, interactive=False, name=swatch(colour, 'line') + f'{p} won after preferences ({n} districts)',
                       style_function=lambda f, c=colour: {'color': c, 'weight': 2.5, 'opacity': 0.95, 'fill': False}).add_to(m10)
    # Booth dots coloured by leading primary party (same leader as the booth maps), one toggleable layer per party
    used_pts = demog_booths.rename(columns={'lat': 'latitude', 'lon': 'longitude'})
    dot_lead = used_pts.booth_id.map(row_lead)
    assert dot_lead.notna().all(), 'a booth used for a catchment has no results'
    for p, n in dot_lead.value_counts().items():
        pts = used_pts[dot_lead == p]
        colour = PARTY_COLOURS.get(p, MINOR_PARTY_COLOUR)
        CompactPoints(pts, None, [DEMOG_DOT_RADIUS] * len(pts), [colour] * len(pts), interactive=False,
                      stroke='white', weight=1.3, fill_opacity=1,
                      name=swatch(colour) + f'{p} leads on primaries ({n:,} booths)').add_to(m10)
    log(f'Step 10 booth dots by leading primary party: {dot_lead.value_counts().to_dict()}')
    DistrictZoom(gdf_districts).add_to(m10)
    finish_map(m10)

    # --- Dashboard page: one tab per map, each map a full folium page in its own iframe (srcdoc) ----------------------
    # Inactive tabs are hidden with visibility (not display:none) so Leaflet keeps its size and tiles draw correctly.
    tabs = [('Leading party by booth', m5), ('Party primary vote share', m6), ('Early vote centres', m7),
            ('Districts', m8), ('Preference distribution', m9), ('Demographics by catchment', m10)]
    t_upd = pd.to_datetime(df_sources.abc_updated.max())
    updated = f'{t_upd.day} {t_upd:%b %Y %H:%M}'
    counted_range = f'{df_sources.counted_pct.min():.0f}-{df_sources.counted_pct.max():.0f}%'   # from the data

    tab_buttons = ''.join(f'<button class="tab{" active" if i == 0 else ""}" data-tab="{i}">{html.escape(t)}</button>'
                          for i, (t, _) in enumerate(tabs))
    tab_frames = ''.join(f'<iframe class="pane{" active" if i == 0 else ""}" id="pane{i}" '
                         f'srcdoc="{html.escape(m.get_root().render(), quote=True)}"></iframe>'
                         for i, (_, m) in enumerate(tabs))

    dashboard_html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>2026 VIC state election - polling booths</title>
<style>
  html, body {{ margin: 0; height: 100%; font-family: Arial, Helvetica, sans-serif; color: {COM['grey'][700]}; }}
  body {{ display: flex; flex-direction: column; }}
  header {{ padding: 10px 16px 0; border-bottom: 1px solid {COM['grey'][200]}; }}
  h1 {{ font-size: 18px; margin: 0 0 2px; }}
  .note {{ font-size: 12px; color: {COM['grey'][400]}; margin-bottom: 8px; }}
  .tab {{ font-size: 14px; padding: 8px 14px; border: none; background: none; cursor: pointer;
          color: {COM['grey'][400]}; border-bottom: 3px solid transparent; }}
  .tab.active {{ color: {COM['grey'][800]}; font-weight: bold; border-bottom-color: {PRIMARY}; }}
  main {{ position: relative; flex: 1; }}
  .pane {{ position: absolute; inset: 0; width: 100%; height: 100%; border: none; visibility: hidden; }}
  .pane.active {{ visibility: visible; }}
</style></head>
<body>
<header>
  <h1>2026 Victorian state election - primary vote by polling booth</h1>
  <div class="note">ABC results as at {updated} (count in progress, {counted_range} counted per electorate). The first two tabs show
  election-day booths, the third early vote centres, the fourth districts (booths and early vote centres added up).
  Shaded areas are each site's Voronoi (nearest-site) area or the district: hover an area for results. Click an area on
  the early vote centre tab to show the districts it counted for, or a district to show its booths and early vote centres.
  The preference distribution tab uses the VEC's final distribution of preferences: hover a district to see where each
  excluded candidate's votes went. The demographics tab shows Census 2021, allocated to election-day booth catchments
  (Voronoi within each district): choose a variable to shade the catchments by it.</div>
  <nav>{tab_buttons}</nav>
</header>
<main>{tab_frames}</main>
<script>
  document.querySelectorAll('.tab').forEach(function(b) {{
    b.onclick = function() {{
      document.querySelectorAll('.tab, .pane').forEach(function(e) {{ e.classList.remove('active'); }});
      b.classList.add('active');
      document.getElementById('pane' + b.dataset.tab).classList.add('active');
    }};
  }});
</script>
</body></html>"""
    log(f'Dashboard: {len(tabs)} tabs, {len(dashboard_html) / 1e6:.1f} MB; header note: ABC results as at {updated}, '
        f'{counted_range} counted')
    return dashboard_html


# ----------------------------------------------------------------------------------------------------------------------
# Encryption (notebook cell 'Export: Encrypted HTML dashboard')
# ----------------------------------------------------------------------------------------------------------------------
def encrypt_html(page_html, password, rounds=KDF_ROUNDS):
    """gzip + AES-256-GCM (key from PBKDF2-SHA256, random salt/IV). Returns the unlock page holding salt, IV and
    ciphertext as base64; the browser decrypts it with Web Crypto when the right password is entered."""
    salt, iv = os.urandom(16), os.urandom(12)
    key = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, rounds, dklen=32)
    packed = gzip.compress(page_html.encode('utf-8'), compresslevel=9)
    ct = AESGCM(key).encrypt(iv, packed, None)   # ciphertext + 16-byte tag (as Web Crypto expects)
    b64 = lambda b: base64.b64encode(b).decode('ascii')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>2026 VIC state election - polling booths</title>
<style>
  html, body {{ margin: 0; height: 100%; font-family: Arial, Helvetica, sans-serif; color: {COM['grey'][700]}; background: {COM['grey'][50]}; }}
  body {{ display: flex; align-items: center; justify-content: center; }}
  form {{ background: white; padding: 24px 28px; border: 1px solid {COM['grey'][200]}; width: 320px; }}
  h1 {{ font-size: 17px; margin: 0 0 14px; }}
  input {{ width: 100%; box-sizing: border-box; font-size: 14px; padding: 8px; border: 1px solid {COM['grey'][300]}; }}
  button {{ margin-top: 12px; width: 100%; font-size: 14px; padding: 9px; border: none; color: white;
           background: {PRIMARY}; cursor: pointer; }}
  button:disabled {{ background: {COM['grey'][300]}; cursor: wait; }}
  #msg {{ font-size: 12px; margin-top: 10px; min-height: 15px; color: {COM['grey'][400]}; }}
</style></head>
<body>
<form id="f">
  <h1>2026 Victorian state election - polling booth maps</h1>
  <input id="pw" type="password" placeholder="Password" autocomplete="current-password" autofocus>
  <button id="go" type="submit">Open</button>
  <div id="msg"></div>
</form>
<script>
  var SALT = "{b64(salt)}", IV = "{b64(iv)}", ROUNDS = {rounds};
  var DATA = "{b64(ct)}";
  function bytes(s) {{ var b = atob(s), a = new Uint8Array(b.length); for (var i = 0; i < b.length; i++) a[i] = b.charCodeAt(i); return a; }}
  document.getElementById('f').onsubmit = async function(e) {{
    e.preventDefault();
    var msg = document.getElementById('msg'), go = document.getElementById('go');
    if (!window.crypto || !crypto.subtle) {{ msg.textContent = 'This browser cannot decrypt the page (open it over https).'; return; }}
    if (!('DecompressionStream' in window)) {{ msg.textContent = 'Please update your browser to open this page.'; return; }}
    go.disabled = true; msg.textContent = 'Unlocking...';
    try {{
      var base = await crypto.subtle.importKey('raw', new TextEncoder().encode(document.getElementById('pw').value),
                                                'PBKDF2', false, ['deriveKey']);
      var key = await crypto.subtle.deriveKey({{name: 'PBKDF2', salt: bytes(SALT), iterations: ROUNDS, hash: 'SHA-256'}},
                                              base, {{name: 'AES-GCM', length: 256}}, false, ['decrypt']);
      var page = await crypto.subtle.decrypt({{name: 'AES-GCM', iv: bytes(IV)}}, key, bytes(DATA));
      var text = await new Response(new Blob([page]).stream().pipeThrough(new DecompressionStream('gzip'))).text();
      document.open(); document.write(text); document.close();
    }} catch (err) {{
      go.disabled = false; msg.textContent = 'Wrong password.';
    }}
  }};
</script>
</body></html>"""


def decrypt_check(locked_html, password):
    """Decrypt an unlock page in Python (same steps as the browser) - used to check the export."""
    get = lambda name: base64.b64decode(locked_html.split(f'{name} = "')[1].split('"')[0])
    rounds = int(locked_html.split('ROUNDS = ')[1].split(';')[0])
    key = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), get('SALT'), rounds, dklen=32)
    return gzip.decompress(AESGCM(key).decrypt(get('IV'), get('DATA'), None)).decode('utf-8')


def read_env_value(path, key):
    """Value of KEY=value in a .env file (ignores blank lines, # comments and surrounding quotes); None if missing."""
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as f:
        for line in f:
            name, sep, value = line.strip().partition('=')
            if sep and not name.startswith('#') and name.strip() == key:
                return value.strip().strip('"').strip("'")
    return None


def latest_data_dir(project_dir):
    """Newest yymmdd-hhmm scrape folder in the project folder that holds the results CSV."""
    found = sorted(d for d in os.listdir(project_dir)
                   if DATA_DIR_PATTERN.match(d) and os.path.exists(os.path.join(project_dir, d, RESULTS_FILE)))
    return os.path.join(project_dir, found[-1]) if found else None


# ----------------------------------------------------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description='Build the password-protected 2026 VIC polling booth dashboard.')
    ap.add_argument('--project-dir', default=DEFAULT_PROJECT_DIR,
                    help='Project folder (default: the folder this script is in)')
    ap.add_argument('--data-dir', help='Scrape folder, absolute or relative to the project folder '
                                       '(default: newest yymmdd-hhmm folder)')
    ap.add_argument('--district-shp', help=f'District boundary shapefile (default: <project>/{DISTRICT_SHP_REL})')
    ap.add_argument('--dop-dir', help=f'VEC preference distribution folder (default: <project>/{DOP_DIR_REL})')
    ap.add_argument('--census-dir', help=f'Census 2021 data folder (default: <project>/{CENSUS_DIR_REL})')
    ap.add_argument('--demog-out', metavar='PATH',
                    help=f'Also write the Step 10 booth demographics CSV here (it is always written to the data folder '
                         f'as {DEMOG_FILE})')
    ap.add_argument('--env-file', help=f'.env file holding {ENV_KEY}= (default: <project>/{ENV_FILE_NAME})')
    ap.add_argument('--out', help=f'Encrypted output file (default: <project>/{ENCRYPTED_FILE_NAME})')
    ap.add_argument('--save-plain', nargs='?', const='', metavar='PATH',
                    help=f'Also save the unencrypted dashboard (default path: <project>/{PLAIN_FILE_NAME})')
    ap.add_argument('--include-evc', action='store_true',
                    help='Include early vote centres on the Step 5/6 booth maps (notebook default: excluded)')
    args = ap.parse_args(argv)

    project_dir = os.path.abspath(args.project_dir)
    if args.data_dir:
        data_dir = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(project_dir, args.data_dir)
    else:
        data_dir = latest_data_dir(project_dir)
        if data_dir is None:
            sys.exit(f'No yymmdd-hhmm data folder with {RESULTS_FILE} found in {project_dir}; use --data-dir.')
    district_shp = args.district_shp or os.path.join(project_dir, DISTRICT_SHP_REL)
    dop_dir = args.dop_dir or os.path.join(project_dir, DOP_DIR_REL)
    census_dir = args.census_dir or os.path.join(project_dir, CENSUS_DIR_REL)
    env_file = args.env_file or os.path.join(project_dir, ENV_FILE_NAME)
    out_file = args.out or os.path.join(project_dir, ENCRYPTED_FILE_NAME)

    for path in (os.path.join(data_dir, RESULTS_FILE), os.path.join(data_dir, SOURCES_FILE), district_shp,
                 *(os.path.join(dop_dir, f) for f in DOP_FILES.values()),
                 *(os.path.join(census_dir, f) for f in CENSUS_FILES.values())):
        if not os.path.exists(path):
            sys.exit(f'Missing input: {path}')

    # Password first, so a missing/short password fails before the slow build
    password = os.environ.get(ENV_KEY) or read_env_value(env_file, ENV_KEY)
    if not password:
        sys.exit(f'No {ENV_KEY} found: set the environment variable or add a line {ENV_KEY}=<password> to {env_file}')
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f'Use a password of at least {MIN_PASSWORD_LENGTH} characters')

    log(f'Data folder: {data_dir}')
    dashboard_html = build_dashboard(data_dir, district_shp, dop_dir, census_dir, demog_out=args.demog_out,
                                     include_evc=args.include_evc)

    if args.save_plain is not None:
        plain_file = args.save_plain or os.path.join(project_dir, PLAIN_FILE_NAME)
        with open(plain_file, 'w', encoding='utf-8') as f:
            f.write(dashboard_html)
        log(f'Saved unencrypted dashboard {plain_file} (do not publish this one)')

    locked_html = encrypt_html(dashboard_html, password)
    assert decrypt_check(locked_html, password) == dashboard_html   # round trip with the real password
    assert dashboard_html[:2000] not in locked_html                 # no readable dashboard content left
    with open(out_file, 'w', encoding='utf-8') as f:
        f.write(locked_html)
    del password
    log(f'Saved {out_file} ({len(locked_html) / 1e6:.1f} MB); decrypts back to the '
        f'{len(dashboard_html) / 1e6:.1f} MB dashboard')


if __name__ == '__main__':
    main()
