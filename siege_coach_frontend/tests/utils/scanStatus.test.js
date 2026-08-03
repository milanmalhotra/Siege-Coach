import { describe, it, expect } from 'vitest'
import { scanStatusLabel, scanProgressPercent } from '../../src/utils/scanStatus.js'

describe('scanStatusLabel', () => {
  it('returns Starting… when scan is null', () => {
    expect(scanStatusLabel(null)).toBe('Starting…')
  })

  it('returns the enrichment label during the enriching phase', () => {
    expect(scanStatusLabel({ phase: 'enriching', matches_done: 5, matches_total: 5, rounds_ingested: 20 }))
      .toBe('Resolving player ranks…')
  })

  it('returns the ingestion progress label otherwise', () => {
    expect(scanStatusLabel({ phase: 'ingesting', matches_done: 2, matches_total: 5, rounds_ingested: 8 }))
      .toBe('8 rounds ingested · match 2 of 5')
  })

  it('returns the ingestion progress label when phase is absent', () => {
    expect(scanStatusLabel({ matches_done: 2, matches_total: 5, rounds_ingested: 8 }))
      .toBe('8 rounds ingested · match 2 of 5')
  })
})

describe('scanProgressPercent', () => {
  it('returns null when scan is null', () => {
    expect(scanProgressPercent(null)).toBeNull()
  })

  it('returns null during the enriching phase, even with a complete matches_total', () => {
    expect(scanProgressPercent({ phase: 'enriching', matches_done: 5, matches_total: 5 })).toBeNull()
  })

  it('returns null when matches_total is 0', () => {
    expect(scanProgressPercent({ phase: 'ingesting', matches_done: 0, matches_total: 0 })).toBeNull()
  })

  it('returns the rounded percent during ingestion', () => {
    expect(scanProgressPercent({ phase: 'ingesting', matches_done: 2, matches_total: 4 })).toBe(50)
  })
})
