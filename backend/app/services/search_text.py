"""What the two searches get to see of a guide.

A guide is found in two ways (see GuideService.search): by MEANING, where a
model turns the text into a vector, and by WORDS, where Postgres looks for the
words of the question. A bare piece of a guide is hard to find either way, for
the same two reasons.

IT DOES NOT SAY WHAT IT IS ABOUT. "Restart the pod, then check its logs" could
come from any of a hundred guides. The name of the guide and of the section
tell them apart, so every piece is searched together with both.

THE NAME IS ONE LONG WORD. The alert is called KubePodCrashLooping, and the
person asking writes "my pod keeps crashing". To Postgres those have no word in
common, and the model cuts the name into fragments like "ku", "##be" and "##lo".
So names are also spelled out: Kube Pod Crash Looping.

None of this is ever shown to anybody. Answers and citations use the text of
the guide exactly as it was written.
"""

import re

#: Before a capital that follows a small letter or a digit (Pod|Crash), and
#: before the last capital of a run of them (API|Down).
_WORD_START = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def spell_out(text: str) -> str:
    """KubeAPIDown -> Kube API Down. Ordinary text stays as it is."""
    return _WORD_START.sub(" ", text)


def both_spellings(text: str) -> str:
    """The name as written and spelled out, for the search by words.

    BOTH, because people use both. Somebody who pastes KubePodCrashLooping from
    a page wants exactly that guide, and only the glued form is unique to it.
    """
    return f"{text}\n{spell_out(text)}"


def piece_name(title: str, section: str | None) -> str:
    """"KubePodCrashLooping › Mitigation": which guide, and where in it."""
    return f"{title} › {section}" if section else title
