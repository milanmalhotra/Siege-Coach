import { describe, it, expect } from 'vitest'
import { makeExampleProfile, isExampleProfile, formDefaults, EXAMPLE_GAMERTAG } from '../../src/utils/exampleProfile.js'

describe('exampleProfile', () => {
  it('builds the GreasyJam profile with no replay folder', () => {
    expect(makeExampleProfile()).toEqual({ gamertag: 'GreasyJam', replayDir: null, example: true })
    expect(EXAMPLE_GAMERTAG).toBe('GreasyJam')
  })

  it('recognises only explicitly flagged profiles', () => {
    expect(isExampleProfile(makeExampleProfile())).toBe(true)
    expect(isExampleProfile({ gamertag: 'GreasyJam', replayDir: 'D:/replays' })).toBe(false)
    expect(isExampleProfile(null)).toBe(false)
  })

  it('never prefills the form with the example identity', () => {
    expect(formDefaults(makeExampleProfile())).toEqual({ gamertag: '', replayDir: '' })
    expect(formDefaults({ gamertag: 'Xquiset', replayDir: 'D:/replays' })).toEqual({ gamertag: 'Xquiset', replayDir: 'D:/replays' })
    expect(formDefaults(null)).toEqual({ gamertag: '', replayDir: '' })
  })
})
