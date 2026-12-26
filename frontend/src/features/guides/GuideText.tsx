import { splitGuideText, splitLinks } from './guideText'

/**
 * A piece of a guide, with its commands set apart.
 *
 * Long commands wrap instead of scrolling sideways. A line that ends at the
 * edge of the box looks finished, and the flag that matters may be past it.
 */
export function GuideText({ text, className = '' }: { text: string; className?: string }) {
  return (
    <div className={`space-y-2 leading-relaxed ${className}`}>
      {splitGuideText(text).map((part, index) =>
        part.kind === 'code' ? (
          <pre
            key={index}
            className="whitespace-pre-wrap break-words rounded bg-slate-100 px-3 py-2 font-mono text-slate-800"
          >
            {part.text}
          </pre>
        ) : (
          <p key={index} className="whitespace-pre-wrap break-words">
            {splitLinks(part.text).map((piece, position) =>
              piece.url === undefined ? (
                piece.text
              ) : (
                <a
                  key={position}
                  href={piece.url}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-2 hover:text-slate-950"
                >
                  {piece.text}
                </a>
              ),
            )}
          </p>
        ),
      )}
    </div>
  )
}
