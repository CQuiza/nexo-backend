import http from 'k6/http'
import { check, sleep } from 'k6'
import { Trend } from 'k6/metrics'

export const options = {
  scenarios: {
    tiles: {
      executor: 'constant-vus',
      vus: Number(__ENV.VUS || 10),
      duration: __ENV.DURATION || '1m',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    tiles_zoom_le_14: ['p(95)<500'],
    tiles_zoom_16: ['p(95)<1000'],
  },
}

const tileLatency = new Trend('tile_latency')
const zoomLe14 = new Trend('tiles_zoom_le_14')
const zoom16 = new Trend('tiles_zoom_16')

const BASE_URL = (__ENV.BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const HOST = __ENV.HOST || 'acme.localhost'
const LON = Number(__ENV.LON || -74.1)
const LAT = Number(__ENV.LAT || 4.6)

function lonToTile(lon, zoom) {
  return Math.floor(((lon + 180) / 360) * Math.pow(2, zoom))
}

function latToTile(lat, zoom) {
  const radians = (lat * Math.PI) / 180
  return Math.floor(
    ((1 - Math.log(Math.tan(radians) + 1 / Math.cos(radians)) / Math.PI) / 2) *
      Math.pow(2, zoom),
  )
}

function tileUrl(base, zoom) {
  const x = lonToTile(LON, zoom)
  const y = latToTile(LAT, zoom)
  return `${base}/${zoom}/${x}/${y}.mvt`
}

export function setup() {
  const response = http.get(`${BASE_URL}/api/v1/public/gis/layers`, {
    headers: { Host: HOST },
  })
  check(response, { 'layers 200': (r) => r.status === 200 })
  const layers = response.json() || []
  const layer = layers.find((item) => item.id === __ENV.LAYER_ID) || layers[0]
  if (!layer) throw new Error('No hay capas públicas para probar teselas.')
  return { tilesUrl: layer.tiles_url }
}

export default function (data) {
  for (const zoom of [10, 14, 16]) {
    const response = http.get(tileUrl(data.tilesUrl, zoom), {
      headers: { Host: HOST },
      tags: { name: `tile-z${zoom}` },
    })
    tileLatency.add(response.timings.duration)
    if (zoom <= 14) zoomLe14.add(response.timings.duration)
    else zoom16.add(response.timings.duration)
    check(response, { [`z${zoom} 200`]: (r) => r.status === 200 })
  }
  sleep(1)
}
