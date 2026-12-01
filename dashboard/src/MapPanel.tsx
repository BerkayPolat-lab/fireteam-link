import { useEffect, useRef } from 'react'
import L from 'leaflet'
import { leafletLayer } from 'protomaps-leaflet'
import 'leaflet/dist/leaflet.css'
import type { Coordinate, Snapshot } from './api'

const colors = ['#18a999', '#5673d9', '#c07826', '#9e57a9']
const center: L.LatLngTuple = [40.781, -73.9655]

export function MapPanel({
  snapshot,
  trailMinutes,
  draft,
  onMapClick,
}: {
  snapshot: Snapshot
  trailMinutes: number
  draft: Coordinate[] | null
  onMapClick: (coordinate: Coordinate) => void
}) {
  const container = useRef<HTMLDivElement>(null)
  const map = useRef<L.Map | null>(null)
  const layer = useRef<L.LayerGroup | null>(null)
  const click = useRef(onMapClick)
  const centered = useRef(false)
  useEffect(() => {
    click.current = onMapClick
  }, [onMapClick])
  useEffect(() => {
    if (!container.current) return
    const instance = L.map(container.current, { scrollWheelZoom: false }).setView(center, 14)
    leafletLayer({
      url: '/api/v1/tiles/basemap.pmtiles',
      flavor: 'light',
      lang: 'en',
      attribution: '© OpenStreetMap contributors, Protomaps',
    }).addTo(instance)
    instance.on('click', (event: L.LeafletMouseEvent) =>
      click.current([event.latlng.lng, event.latlng.lat]),
    )
    map.current = instance
    layer.current = L.layerGroup().addTo(instance)
    const observer = new ResizeObserver(() => instance.invalidateSize())
    observer.observe(container.current)
    return () => {
      observer.disconnect()
      instance.remove()
      map.current = null
      layer.current = null
      centered.current = false
    }
  }, [])
  useEffect(() => {
    const group = layer.current
    if (!group || !map.current) return
    group.clearLayers()
    const positions: L.LatLngTuple[] = []
    for (const tracker of snapshot.trackers) {
      const color = colors[(tracker.dev_id - 1) % colors.length] ?? '#18a999'
      const points = (snapshot.trails[tracker.dev_id] ?? []).filter(
        ([time]) => time * 1000 >= snapshot.server_time_ms - trailMinutes * 60_000,
      )
      if (points.length > 1)
        L.polyline(
          points.map<L.LatLngTuple>(([, lat, lon]) => [lat, lon]),
          { color, weight: 3 },
        ).addTo(group)
      if (!tracker.fix) continue
      const position: L.LatLngTuple = [tracker.fix.lat, tracker.fix.lon]
      positions.push(position)
      const label = document.createElement('span')
      label.textContent =
        snapshot.devices.find((d) => d.dev_id === tracker.dev_id)?.label ??
        `Tracker ${tracker.dev_id}`
      L.circleMarker(position, {
        radius: 8,
        color: 'white',
        weight: 2,
        fillColor: color,
        fillOpacity: tracker.fix.valid ? 1 : 0.5,
      })
        .bindTooltip(label, { permanent: true, direction: 'top' })
        .addTo(group)
    }
    if (!centered.current && positions.length) {
      map.current.fitBounds(positions, { padding: [35, 35], maxZoom: 15 })
      centered.current = true
    }
    for (const fence of snapshot.geofences) {
      const ring = fence.polygon.coordinates[0] ?? []
      const label = document.createElement('span')
      label.textContent = fence.name
      L.polygon(
        ring.map<L.LatLngTuple>(([lon, lat]) => [lat, lon]),
        { color: '#485acc', weight: 2 },
      )
        .bindTooltip(label)
        .addTo(group)
    }
    if (draft?.length) {
      const points: L.LatLngTuple[] = draft.map(([lon, lat]) => [lat, lon])
      L.polyline(points.length >= 3 ? [...points, points[0]!] : points, {
        color: '#b27622',
        dashArray: '6 5',
      }).addTo(group)
      for (const point of points)
        L.circleMarker(point, { radius: 5, color: '#b27622' }).addTo(group)
    }
  }, [snapshot, trailMinutes, draft])
  return <div ref={container} className="map" aria-label="Tracker map" aria-disabled={false} />
}
