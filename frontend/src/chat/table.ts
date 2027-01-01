import type { Artifact } from '../api/agent'
import type { World } from '../api/world'
import { delay, groupLabel, GROUPS, METRICS, metricValue } from './charts'

export type Table = { headers: string[]; rows: string[][] }
type Company = Pick<World['company'], 'timezone' | 'display_units'>

const STATUS = {
  planned: 'Not departed',
  in_transit: 'On the road',
  idle: 'Waiting',
  arrived: 'Arrived',
  delivered: 'Delivered',
} as Record<string, string>

const MPH_PER_MPS = 2.23694
const MM_PER_INCH = 25.4

function peak(kind: 'wind' | 'rain', value: number, units: Company['display_units']): string {
  if (kind === 'wind') {
    return units === 'imperial'
      ? `${Math.round(value * MPH_PER_MPS)} mph`
      : `${Math.round(value * 3.6)} km/h`
  }
  return units === 'imperial' ? `${(value / MM_PER_INCH).toFixed(1)} in/h` : `${value} mm/h`
}

export function distance(km: number, units: Company['display_units']): string {
  return units === 'imperial' ? `${Math.round(km * 0.621371)} mi` : `${km} km`
}

/** The backend sends UTC and SI. This is the edge where they become local (ADR 0004). */
export function toTable(artifact: Artifact, company: Company): Table {
  const time = (iso: string) =>
    new Intl.DateTimeFormat('en-US', {
      timeZone: company.timezone,
      weekday: 'short',
      hour: 'numeric',
      minute: '2-digit',
    }).format(new Date(iso))

  switch (artifact.type) {
    case 'shipments':
      return {
        headers: ['Shipment', 'Truck', 'From → to', 'Status', 'Orders', 'Planned arrival'],
        rows: artifact.data.rows.map((r) => [
          r.code,
          r.truck,
          `${r.origin} → ${r.destination}`,
          r.inside_now ? 'Inside the area' : STATUS[r.status],
          r.orders.map((o) => `${o.code} (${o.customer})`).join(', '),
          time(r.planned_arrival_at),
        ]),
      }
    case 'trucks':
      return {
        headers: ['Truck', 'Status', 'Home'],
        rows: artifact.data.rows.map((r) => [r.code, STATUS[r.status] ?? r.status, r.home]),
      }
    case 'warehouses':
      return {
        headers: ['Warehouse', 'Name', 'Capacity', 'Hazards'],
        rows: artifact.data.rows.map((r) => [
          r.code,
          r.name,
          `${r.capacity_pallets} pallets`,
          r.hazards.join(', ') || 'None',
        ]),
      }
    case 'reroute_plan':
      return {
        headers: [
          'Shipment',
          'Truck',
          'Old → new',
          'Extra road',
          'New arrival',
          'Road in the storm',
        ],
        rows: artifact.data.rows.map((r) => [
          r.code,
          r.truck,
          `${r.old_destination} → ${r.destination}`,
          (r.extra_km > 0 ? '+' : '') + distance(r.extra_km, company.display_units),
          time(r.arrival),
          `${distance(r.storm_km_old, company.display_units)} → ${distance(r.storm_km_new, company.display_units)}`,
        ]),
      }
    case 'schedule':
      return {
        headers: ['Shipment', 'Truck', 'From → to', 'Status', 'Planned', 'Expected', 'Delay'],
        rows: artifact.data.rows.map((r) => [
          r.code,
          r.truck,
          `${r.origin} → ${r.destination}${r.diverted ? ' (changed)' : ''}`,
          STATUS[r.status],
          time(r.planned_arrival),
          time(r.expected_arrival),
          delay(r.delay_min),
        ]),
      }
    case 'orders':
      return {
        headers: ['Order', 'Shipment', 'Customer', 'Pallets', 'Due', 'Customer note'],
        rows: artifact.data.rows.map((r) => [
          r.code,
          r.shipment,
          r.customer,
          String(r.pallets),
          time(r.due_at),
          r.note ?? '',
        ]),
      }
    case 'metrics': {
      const { metric, group_by, rows } = artifact.data
      return {
        headers: [GROUPS[group_by], METRICS[metric], 'Finished deliveries'],
        rows: rows.map((r) => [
          groupLabel(r.code, group_by),
          metricValue(r.value, metric),
          String(r.deliveries),
        ]),
      }
    }
    case 'hazards':
      return {
        headers: ['Hazard', 'Name', 'Peak', 'Until'],
        rows: artifact.data.rows.map((r) => [
          r.code,
          r.name,
          peak(r.kind, r.peak, company.display_units),
          time(r.ends_at),
        ]),
      }
  }
}
