/**
 * One guide, from beginning to end.
 *
 * The Ask page shows the few paragraphs that fit a question. This is what is
 * around them: what to check before running a command, and what to do if it does
 * not help.
 */

import { useEffect, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'

import {
  EmptyState,
  ErrorState,
  NotFound,
  Spinner,
} from '../../components/Feedback'
import { useService } from '../services/queries'
import { GuideText } from './GuideText'
import { useGuide, useGuideFile, useGuideText } from './queries'
import type { GuideSection } from './types'

export default function GuidePage() {
  const { guideId } = useParams()
  const id = Number(guideId)
  const guide = useGuide(id)
  const service = useService(guide.data?.service_id ?? NaN)

  if (!Number.isFinite(id)) return <NotFound />
  if (guide.isLoading) return <Spinner label="Loading guide" />
  if (!guide.data) {
    return <ErrorState error={guide.error} onRetry={() => void guide.refetch()} />
  }

  return (
    <article className="max-w-3xl">
      <Link
        to={`/services/${guide.data.service_id}`}
        className="text-sm text-slate-500 hover:text-slate-900"
      >
        ← {service.data?.name ?? 'Service'}
      </Link>
      <h1 className="mt-3 text-2xl font-semibold tracking-tight break-words text-slate-900">
        {guide.data.title}
      </h1>
      {guide.data.is_pdf ? <PdfFile guideId={id} /> : <Sections guideId={id} />}
    </article>
  )
}

function Sections({ guideId }: { guideId: number }) {
  const [searchParams] = useSearchParams()
  const wanted = searchParams.get('section')
  const text = useGuideText(guideId)

  if (text.isLoading) return <Spinner label="Loading guide" />
  if (!text.data) {
    return <ErrorState error={text.error} onRetry={() => void text.refetch()} />
  }
  if (text.data.length === 0) return <EmptyState title="There is no text in this guide" />

  const target = text.data.findIndex(({ name }) => name !== null && name === wanted)
  return text.data.map((section, index) => (
    <Section key={index} section={section} isTarget={index === target} />
  ))
}

function Section({ section, isTarget }: { section: GuideSection; isTarget: boolean }) {
  const element = useRef<HTMLElement>(null)

  // By hand, because the browser looked for the place when the page opened, and
  // then there was no text yet.
  useEffect(() => {
    if (isTarget) element.current?.scrollIntoView()
  }, [isTarget])

  return (
    <section
      ref={element}
      className={`mt-6 scroll-mt-6 ${
        isTarget ? '-ml-4 border-l-4 border-slate-400 pl-3' : ''
      }`}
    >
      {section.name !== null && (
        <h2 className="mb-2 text-base font-semibold break-words text-slate-900">
          {section.name}
        </h2>
      )}
      <GuideText text={section.text} className="text-sm text-slate-700" />
    </section>
  )
}

/**
 * A PDF opens in the browser's own viewer: with its pictures and tables, at the
 * right page, and with commands that can be copied without surprises.
 */
function PdfFile({ guideId }: { guideId: number }) {
  const [searchParams] = useSearchParams()
  const page = Number(searchParams.get('page'))
  const file = useGuideFile(guideId)
  const address = useAddressOf(file.data)

  if (file.isError) {
    return <ErrorState error={file.error} onRetry={() => void file.refetch()} />
  }
  if (address === null) return <Spinner label="Loading the PDF" />
  return (
    <a
      href={page > 0 ? `${address}#page=${page}` : address}
      target="_blank"
      rel="noreferrer"
      className="mt-6 inline-block rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800"
    >
      {page > 0 ? `Open the PDF at page ${page}` : 'Open the PDF'}
    </a>
  )
}

/** An address for a file that this page already has. Gone when the page is. */
function useAddressOf(file: Blob | undefined): string | null {
  const [address, setAddress] = useState<string | null>(null)

  useEffect(() => {
    if (!file) return
    const created = URL.createObjectURL(file)
    setAddress(created)
    return () => URL.revokeObjectURL(created)
  }, [file])

  return address
}
