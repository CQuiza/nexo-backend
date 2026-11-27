import http from 'k6/http'
import { check, sleep } from 'k6'
import { Trend } from 'k6/metrics'

export const options = {
  scenarios: {
    api: {
      executor: 'constant-vus',
      vus: Number(__ENV.VUS || 50),
      duration: __ENV.DURATION || '2m',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{name:catalog}': ['p(95)<300'],
    'http_req_duration{name:detail}': ['p(95)<300'],
    'http_req_duration{name:records}': ['p(95)<1000'],
    'http_req_duration{name:dashboard}': ['p(95)<300'],
  },
}

const catalogLatency = new Trend('catalog_latency')
const detailLatency = new Trend('detail_latency')
const recordsLatency = new Trend('records_latency')
const dashboardLatency = new Trend('dashboard_latency')

const BASE_URL = (__ENV.BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const HOST = __ENV.HOST || 'acme.localhost'
const DATASET_ID = __ENV.DATASET_ID || ''
const DASHBOARD = __ENV.DASHBOARD || 'municipal'
const API_KEY = __ENV.API_KEY || ''

function headers() {
  const result = { Host: HOST }
  if (API_KEY) result['X-API-Key'] = API_KEY
  return result
}

function timed(name, url, trend) {
  const response = http.get(url, { headers: headers(), tags: { name } })
  trend.add(response.timings.duration)
  check(response, { [`${name} status 200`]: (r) => r.status === 200 })
  return response
}

export default function () {
  const catalog = timed(
    'catalog',
    `${BASE_URL}/api/v1/public/catalog/datasets?limit=12`,
    catalogLatency,
  )
  let datasetId = DATASET_ID
  if (!datasetId && catalog.status === 200) {
    const items = catalog.json('items') || []
    if (items.length > 0) datasetId = items[0].id
  }
  if (datasetId) {
    timed('detail', `${BASE_URL}/api/v1/public/catalog/datasets/${datasetId}`, detailLatency)
    timed(
      'records',
      `${BASE_URL}/api/v1/public/catalog/datasets/${datasetId}/records?limit=50`,
      recordsLatency,
    )
  }
  timed(
    'dashboard',
    `${BASE_URL}/api/v1/public/analytics/dashboards/${DASHBOARD}/data`,
    dashboardLatency,
  )
  sleep(1)
}
