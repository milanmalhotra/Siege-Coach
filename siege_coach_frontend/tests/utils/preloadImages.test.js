// src/preloadImages.test.js
import { describe, it, expect, afterEach } from 'vitest'
import { preloadImages } from '../../src/utils/preloadImages.js'

describe('preloadImages', () => {
  afterEach(() => {
    delete globalThis.Image
  })

  it('does nothing outside a browser (no Image global) -- this project\'s own test environment', () => {
    expect(() => preloadImages(['/a.png', '/b.png'])).not.toThrow()
  })

  it('creates an Image and sets src for every non-null url when Image exists', () => {
    const created = []
    globalThis.Image = class {
      set src(url) { created.push(url) }
    }
    preloadImages(['/a.png', null, '/b.png', undefined, '/c.png'])
    expect(created).toEqual(['/a.png', '/b.png', '/c.png'])
  })
})
