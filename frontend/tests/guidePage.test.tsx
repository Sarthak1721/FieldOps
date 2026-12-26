/** Reading one guide: Markdown on the page, a PDF in the browser's own viewer. */

import { screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import type { Guide, GuideSection } from '../src/features/guides/types'
import { CHECKOUT, refusal, renderApp } from './renderApp'

const GUIDE: Guide = {
  id: 3,
  service_id: 1,
  title: 'CheckoutReturns502',
  original_filename: 'CheckoutReturns502.md',
  byte_size: 2048,
  is_pdf: false,
  page_count: null,
  status: 'ready',
  error_message: null,
  created_at: '2026-01-01T00:00:00Z',
}

const SECTIONS: GuideSection[] = [
  { name: null, text: 'Written after the outage in May.' },
  { name: 'Meaning', text: 'No healthy server. See [the docs](https://example.com/502).' },
  {
    name: 'Mitigation › Right after a deploy',
    text: 'Undo it:\n\n```shell\nkubectl rollout undo deploy/checkout-api\n```',
  },
]

// What jsdom does not have: no layout means no scrolling, and no viewer means no
// addresses for files.
const scrolledTo: Element[] = []
const opened: Blob[] = []
Element.prototype.scrollIntoView = function (this: Element) {
  scrolledTo.push(this)
}
URL.createObjectURL = (file) => `blob:http://localhost/${opened.push(file as Blob)}`
URL.revokeObjectURL = () => {}

beforeEach(() => {
  scrolledTo.length = 0
  opened.length = 0
})

describe('a Markdown guide', () => {
  const routes = {
    'GET /guides/3': () => [200, GUIDE] as [number, unknown],
    'GET /guides/3/text': () => [200, SECTIONS] as [number, unknown],
    'GET /services/1': () => [200, CHECKOUT] as [number, unknown],
  }

  it('is there from beginning to end', async () => {
    renderApp('/guides/3', routes)

    expect(await screen.findByText('Written after the outage in May.')).toBeInTheDocument()
    expect(screen.getAllByRole('heading').map((heading) => heading.textContent)).toEqual([
      'CheckoutReturns502',
      'Meaning',
      'Mitigation › Right after a deploy',
    ])
    expect(screen.getByText('kubectl rollout undo deploy/checkout-api').tagName).toBe('PRE')
    expect(screen.getByRole('link', { name: 'the docs' })).toHaveAttribute(
      'href',
      'https://example.com/502',
    )
    expect(await screen.findByRole('link', { name: '← Checkout API' })).toHaveAttribute(
      'href',
      '/services/1',
    )
    // Nothing pointed at a place in it, so it starts at the beginning.
    expect(scrolledTo).toEqual([])
  })

  it('opens at the section that somebody came for', async () => {
    const place = new URLSearchParams({ section: 'Mitigation › Right after a deploy' })
    renderApp(`/guides/3?${place}`, routes)

    const command = await screen.findByText('kubectl rollout undo deploy/checkout-api')
    expect(scrolledTo).toHaveLength(1)
    expect(scrolledTo[0]).toContainElement(command)
  })
})

describe('a PDF', () => {
  it('opens at the page that somebody came for', async () => {
    renderApp('/guides/3?page=42', {
      'GET /guides/3': () => [200, { ...GUIDE, is_pdf: true, page_count: 200 }],
      'GET /guides/3/file': () => [200, '%PDF-1.4'],
      'GET /services/1': () => [200, CHECKOUT],
    })

    const link = await screen.findByRole('link', { name: 'Open the PDF at page 42' })
    expect(link).toHaveAttribute('href', 'blob:http://localhost/1#page=42')
    expect(link).toHaveAttribute('target', '_blank')
    expect(opened).toHaveLength(1)
  })

  it('says why if the file cannot be had', async () => {
    renderApp('/guides/3', {
      'GET /guides/3': () => [200, { ...GUIDE, is_pdf: true }],
      'GET /guides/3/file': () => refusal(422, 'business_rule', 'Stored file is missing.'),
      'GET /services/1': () => [200, CHECKOUT],
    })

    expect(await screen.findByText('Stored file is missing.')).toBeInTheDocument()
  })
})

it('is one click away from the service it belongs to', async () => {
  renderApp('/services/1', {
    'GET /services/1': () => [200, CHECKOUT],
    'GET /incidents': () => [200, { items: [], total: 0, limit: 10, offset: 0 }],
    'GET /services/1/guides': () => [200, [GUIDE]],
    'GET /services/1/alert-key': () => [200, null],
  })

  const guides = (await screen.findByRole('heading', { name: 'Guides' })).closest('section')!
  expect(
    await within(guides).findByRole('link', { name: 'CheckoutReturns502' }),
  ).toHaveAttribute('href', '/guides/3')
})
