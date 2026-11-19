// Offline basemap check page (plan P6): Leaflet plus protomaps-leaflet reading the sample
// PMTiles archive through HTTP range requests, as the dashboard will in Phase 9.
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { leafletLayer } from 'protomaps-leaflet'

const SAMPLE_CENTER: L.LatLngTuple = [40.781, -73.9655]

const element = document.getElementById('map')
if (element === null) {
  throw new Error('missing #map')
}

const map = L.map(element, { zoomControl: false }).setView(SAMPLE_CENTER, 15)
leafletLayer({
  url: '/api/v1/tiles/basemap.pmtiles',
  flavor: 'light',
  lang: 'en',
  attribution: '© OpenStreetMap contributors, Protomaps',
}).addTo(map)
