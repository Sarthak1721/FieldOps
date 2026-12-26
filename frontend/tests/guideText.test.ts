/** Splitting a guide into prose and commands. */

import { describe, expect, it } from 'vitest'

import { splitGuideText } from '../src/features/guides/guideText'

describe('splitGuideText', () => {
  it('sets commands apart from the text around them', () => {
    const text = 'Undo it:\n\n```shell\nkubectl rollout undo deploy/api\n```\n\nThen wait.'

    expect(splitGuideText(text)).toEqual([
      { kind: 'prose', text: 'Undo it:' },
      { kind: 'code', text: 'kubectl rollout undo deploy/api' },
      { kind: 'prose', text: 'Then wait.' },
    ])
  })

  it('never changes a command', () => {
    // The indentation of YAML means something, on the first line as well, and so
    // does an empty line in it.
    const yaml = '  spec:\n    replicas: 3\n\n    # do not touch\n    paused: false'

    expect(splitGuideText('```yaml\n' + yaml + '\n```')).toEqual([
      { kind: 'code', text: yaml },
    ])
  })

  it('keeps a script together that has no end', () => {
    // A very long one is stored in several pieces, and only the last of them
    // has the closing marks.
    expect(splitGuideText('```\nstep one\nstep two')).toEqual([
      { kind: 'code', text: 'step one\nstep two' },
    ])
  })

  it('does not take a few words in backticks for a block', () => {
    expect(splitGuideText('```df -h``` shows it.')).toEqual([
      { kind: 'prose', text: '```df -h``` shows it.' },
    ])
  })

  it('leaves everything else as it was written', () => {
    // Including things that look like HTML. <namespace> is a placeholder, and
    // without it the command below means something else.
    const text = '* Use `kubectl -n <namespace>`\n* See [the docs](https://example.com)'

    expect(splitGuideText(text)).toEqual([{ kind: 'prose', text }])
  })
})
