import { humanise } from '../features/assets/types'

/**
 * Colour-coded status pills.
 *
 * COLOUR IS NEVER THE ONLY SIGNAL. Every badge carries its text, so the
 * meaning survives a monochrome print, a screenshot in a report, and the
 * ~8% of men with red-green colour vision deficiency — who are exactly the
 * population working in industrial maintenance. Colour is an accelerator for
 * people who can use it, not the message.
 */

const TONES = {
  green: 'bg-emerald-50 text-emerald-800 ring-emerald-600/20',
  amber: 'bg-amber-50 text-amber-800 ring-amber-600/20',
  red: 'bg-red-50 text-red-800 ring-red-600/20',
  slate: 'bg-slate-100 text-slate-700 ring-slate-500/20',
} as const

type Tone = keyof typeof TONES

function Pill({ tone, children }: { tone: Tone; children: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}
    >
      {children}
    </span>
  )
}

const STATUS_TONE: Record<string, Tone> = {
  operational: 'green',
  under_maintenance: 'amber',
  decommissioned: 'slate',
}

const CRITICALITY_TONE: Record<string, Tone> = {
  low: 'slate',
  medium: 'slate',
  high: 'amber',
  critical: 'red',
}

const RESULT_TONE: Record<string, Tone> = {
  pass: 'green',
  needs_attention: 'amber',
  fail: 'red',
}

export function StatusBadge({ value }: { value: string }) {
  return <Pill tone={STATUS_TONE[value] ?? 'slate'}>{humanise(value)}</Pill>
}

export function CriticalityBadge({ value }: { value: string }) {
  return <Pill tone={CRITICALITY_TONE[value] ?? 'slate'}>{humanise(value)}</Pill>
}

export function ResultBadge({ value }: { value: string }) {
  return <Pill tone={RESULT_TONE[value] ?? 'slate'}>{humanise(value)}</Pill>
}
