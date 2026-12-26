import { humanise } from '../features/services/types'

/**
 * Colour-coded status pills.
 *
 * COLOUR IS NEVER THE ONLY SIGNAL. Every badge carries its text, so the
 * meaning survives a screenshot in a report, a phone at its lowest brightness
 * at 3 a.m., and the ~8% of men with red-green colour vision deficiency.
 * Colour is an accelerator for people who can use it, not the message.
 *
 * AND IT IS KEPT FOR THINGS THAT ARE WRONG RIGHT NOW. A service's importance
 * used to have a red pill for "critical" too, so a list of perfectly healthy
 * services looked like an emergency. That one is plain text now.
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
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${TONES[tone]}`}
    >
      {children}
    </span>
  )
}

const STATUS_TONE: Record<string, Tone> = {
  healthy: 'green',
  down: 'red',
  retired: 'slate',
}

const SEVERITY_TONE: Record<string, Tone> = {
  warning: 'amber',
  critical: 'red',
}

export function StatusBadge({ value }: { value: string }) {
  return <Pill tone={STATUS_TONE[value] ?? 'slate'}>{humanise(value)}</Pill>
}

export function SeverityBadge({ value }: { value: string }) {
  return <Pill tone={SEVERITY_TONE[value] ?? 'slate'}>{humanise(value)}</Pill>
}
