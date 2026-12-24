"""Official transcripts are read without ever mixing up who is speaking: the readers, the gate, the dates, Hansard's data.

Every person, figure and sentence is invented (tests/invented_sessions.py sets them out as each source does).
A paragraph of a question carries the word ASKED: it must never turn up in a statement.
"""
import json
import random
import re

import pytest

import interviews
from invented_sessions import (ADDRESS, BACK, DAY, FRONT, LABELS, OWN, PERSON, SETTINGS, answer, contribution, debate, lines, page, parse, read, session,
                               words_of, write)

OFFICIAL = ["committee", "hansard", "compilation", "whitehouse"]


def texts(statements):
    return [s["text"] for s in statements]


def leaked(statements):
    return [s["text"] for s in statements if "ASKED" in s["text"]]


# ---------------------------------------------------------------- every layout, however the page is made

@pytest.mark.parametrize("setting", SETTINGS + ["list"])
@pytest.mark.parametrize("layout", OFFICIAL + ["plain"])
def test_every_layout_gives_the_politicians_words_and_nothing_else(layout, setting):
    turns = session(8)
    statements, checked = read(turns, layout, setting)
    assert checked.refused == "" and not checked.left_out
    assert " ".join(texts(statements)) == words_of(turns, "answers")             # all of it, in order, and not a word more
    assert {s["speaker"] for s in statements} == {PERSON}
    own = OWN[layout].strip(" :.")
    assert checked.counts[own] == 8 and sum(checked.counts.values()) == 17
    # the question is kept beside its answer, under the label of whoever asked it, and is no statement
    context = [s["context"] for s in statements if "context" in s]
    assert len(context) == 8 and all("ASKED" in c["text"] and c["label"] not in (own, PERSON) for c in context)
    assert {c["label"] for c in context} == {
        "committee": {"Invented Member", "Dame Other Example", "Mr Third Sample", "Chloë D’Example-Šmith", "Chair"},
        "hansard": {"Invented Member", "Dame Other Example", "Mr Third Sample", "Chloë D’Example-Šmith", "Mr Speaker"},
        "compilation": {"Q", "Ms. Sample"}, "whitehouse": {"Q"}, "plain": {"Laura Example"}}[layout]


@pytest.mark.parametrize("layout", OFFICIAL)
def test_text_cut_at_a_fixed_width_with_nothing_to_mark_paragraphs_is_refused(layout):
    long = [(kind, k, [f"{p} And here are many more invented words, so that this paragraph runs over several lines of the page." for p in ps]) for kind, k, ps in session(8)]
    with pytest.raises(interviews.NeedsTranscript, match="nothing marks where a paragraph begins"):
        read(long, layout, "pre, nothing marks a paragraph")
    # a transcript typed by hand may be set like this: its lines are joined again
    raw = write(long, "plain", "pre, nothing marks a paragraph")[0].split("<pre>")[1].split("</pre>")[0]
    statements, checked = parse(raw, "text")
    assert checked.refused == "" and " ".join(texts(statements)) == words_of(long, "answers")


def test_nobody_is_quoted_with_half_a_sentence():
    turns = session(60)
    turns[5] = ("answers", 3, ["We did not say answer 3a", "that we would sell"])
    turns[6] = ("asks", 4, ["it all. ASKED about it."])
    statements, checked = read(turns, "whitehouse", "br", lose={6})
    assert checked.refused == "" and not any("answer 3a" in t for t in texts(statements)) and leaked(statements) == []


def test_the_reader_is_chosen_by_the_address():
    assert {k: interviews.layout_for(a) for k, a in ADDRESS.items()} == {k: k for k in ADDRESS}
    for address, layout in {"https://obamawhitehouse.archives.gov/the-press-office/x": "whitehouse", "https://www.whitehouse.gov/x": "whitehouse",
                            "https://www.govinfo.gov/content/pkg/CREC-2026-01-01/html/x.htm": "plain", "https://committees.parliament.uk/work/1/": "plain",
                            "https://whitehouse.gov.invented.example/x": "plain", "transcripts/invented.txt": "plain", "": "plain"}.items():
        assert interviews.layout_for(address) == layout


# ---------------------------------------------------------------- a label is lost

@pytest.mark.parametrize("setting", ["text", "p", "bold", "pre, indented"])
@pytest.mark.parametrize("layout", OFFICIAL + ["plain"])
def test_a_question_that_lost_its_label_is_never_a_statement(layout, setting):
    """The danger this step exists to rule out: the question would read as the end of the answer before it."""
    turns = session(8)
    for place in [i for i, t in enumerate(turns) if t[0] == "asks"]:
        statements, checked = read(turns, layout, setting, lose={place})
        assert leaked(statements) == []
        if place in (0, len(turns) - 1):                                         # above the first answer, or after the last
            continue
        assert checked.refused or sum(checked.left_out.values()) == 1
        before = turns[place - 1][2][0]
        assert before not in " ".join(texts(statements))                         # the turn that swallowed it is gone, not trimmed


@pytest.mark.parametrize("layout", OFFICIAL + ["plain"])
def test_no_mix_of_lost_labels_turns_a_question_into_a_statement(layout):
    rng = random.Random(24)
    turns = session(12)
    outcomes = {"refused": 0, "read": 0}
    for size in (2, 3, 5, 9, 14, 20, 25):
        for _ in range(12):
            setting = rng.choice(["text", "p", "br", "pre, blank lines"])
            try:
                statements, checked = read(turns, layout, setting, lose=set(rng.sample(range(len(turns)), size)))
            except interviews.NeedsTranscript:
                statements, checked = [], interviews.Checked(refused="cannot be read")
            assert leaked(statements) == []
            outcomes["refused" if checked.refused else "read"] += 1
    assert outcomes["refused"] > 50                                              # labels missing all over: the whole transcript is refused


FOLLOW_UPS = {
    "committee": [("Thank you, Prime Minister. ASKED about the invented port.", "spoken to them"), ("ASKED again. Prime Minister, the invented port is shut.", "spoken to them"),
                  ("ASKED on the port, is it going to open at last in the new year?", "asking a question"), ("ASKED, and do you know when that will be? Thank you.", "asking a question")],
    "hansard": [("ASKED on the port. Will the Prime Minister come and see it?", "spoken to them"), ("I thank the Prime Minister, ASKED about the port.", "spoken to them"),
                ("ASKED on the port, is it going to open at last in the new year?", "asking a question")],
    "compilation": [("Mr. President, ASKED about the invented port.", "spoken to them"), ("Thank you, Mr. Placeholder. ASKED about the port.", "spoken to them"),
                    ("ASKED on the port, do you still think that it will open this year?", "asking a question")],
    "whitehouse": [("Thank you, Mr. President. ASKED about the invented port.", "spoken to them"), ("ASKED on the port, are you worried about the invented cranes?", "asking a question")],
}


@pytest.mark.parametrize("layout", OFFICIAL)
def test_a_lost_question_is_caught_when_somebody_else_speaks_next(layout):
    """Then the politician's own label does not come again to give it away, so what the words say has to."""
    for words, reason in FOLLOW_UPS[layout]:
        turns = session(8)
        turns.insert(8, ("asks", 3, [words]))
        turns.insert(9, ("asks", 2, ["ASKED by another member?"]))
        statements, checked = read(turns, layout, "p", lose={8})
        assert leaked(statements) == [] and checked.refused == ""
        assert sum(checked.left_out.values()) == 1 and reason in next(iter(checked.left_out))
        assert "answer 4a" not in " ".join(texts(statements)) and "answer 5a" in " ".join(texts(statements))
        assert not any("context" in s and words[:20] in s["context"]["text"] for s in statements)


@pytest.mark.parametrize("layout", ["committee", "compilation", "whitehouse", "plain"])
def test_two_peoples_words_in_one_paragraph(layout):
    """A line break is lost: a label stands in the middle of the politician's paragraph."""
    turns = session(8)
    rows = lines(turns, layout)
    at = next(i for i, (name, _) in enumerate(rows) if i > 6 and name and not name.startswith((OWN[layout], "Ms. ")))
    glued = rows[:at - 1] + [(rows[at - 1][0], f"{rows[at - 1][1]} {rows[at][0]}{rows[at][1]}")] + rows[at + 1:]
    raw = "\n".join(FRONT[layout] + [a + b for a, b in glued] + BACK.get(layout, []))
    statements, checked = parse(raw, "text", labels=LABELS[layout], address=ADDRESS[layout])
    assert statements == [] and "contain another speaker's label or a question marker (at most 1 in 100 may)" in checked.refused


@pytest.mark.parametrize("layout", ["committee", "compilation", "whitehouse"])
def test_one_such_paragraph_in_a_long_session_costs_its_turn_and_not_the_session(layout):
    """Nothing is taken from the turn, so leaving it out is as safe as refusing the hundred clearly labelled ones around it."""
    turns = session(60)
    glue = {"committee": " Chair: ", "compilation": " Q. ", "whitehouse": " Q    "}[layout]
    turns[41] = ("answers", 21, [f"We built 2,200,000 invented homes, says answer 21a.{glue}ASKED in the same paragraph?"])
    statements, checked = read(turns, layout, "p")
    assert checked.refused == "" and leaked(statements) == [] and checked.left_out == {"holding another speaker's label or a question marker": 1}
    said = " ".join(texts(statements))
    assert "answer 21a" not in said and "answer 20a" in said and "answer 22a" in said
    assert "context" in next(s for s in statements if "answer 22a" in s["text"]) and not any("same paragraph" in s["context"]["text"] for s in statements if "context" in s)
    turns[81] = ("answers", 41, [f"We built 4,200,000 invented homes, says answer 41a.{glue}ASKED again?"])          # 2 of 121 are more than 1 in 100
    assert "2 of 121 turns, under the label of Invented Placeholder, contain another speaker's label" in read(turns, layout, "p")[1].refused


@pytest.mark.parametrize("inside,layout,verdict", [
    ("We will. Q. Mr. President, why?", "compilation", "sure"),
    ("We will. Q  Why now?", "whitehouse", "sure"),
    ("We will. Q12 Invented Member: Why?", "committee", "sure"),
    ("We will. Chair: Order.", "committee", "sure"),
    ("We will. Dame Unknown Person: Why?", "committee", "maybe"),
    ("We will. AIDE: Last one.", "whitehouse", "maybe"),
    ("We will. Invented Member Thank you, Chair.", "committee", "maybe"),
    ("We will. Ms. Sample. Why not?", "compilation", "maybe"),
    ("Invented Member (Invented North) (Lab) Will he?", "hansard", "sure"),
    ("We had a Q&A, and a Q and A, and a Q-and-A, and growth in Q3. Q4 GDP was good.", "whitehouse", ""),
    ("I will say this: we did it. Look: we built it.", "committee", ""),
    ("I met John Q. Public and Ms. Sample.", "compilation", ""),
    ("Chair, I agree. The Chair is right. Invented Member is right too.", "committee", ""),
])
def test_labels_in_the_middle_of_a_paragraph(inside, layout, verdict):
    known = {"Chair", "Invented Member", "Ms. Sample", "The Prime Minister"}
    assert interviews.label_inside(interviews.tidy(inside), layout, known) == verdict


# ---------------------------------------------------------------- forms a label can take

@pytest.mark.parametrize("layout,line,who", [
    ("committee", "Q1   Invented Member: Words.", "Invented Member"), ("committee", "Q1Invented Member: Words.", "Invented Member"),
    ("committee", "Q.12 Chair: Words.", "Chair"), ("committee", "1. Chair: Words.", "Chair"), ("committee", "12 Chair: Words.", "Chair"),
    ("committee", "Chair:Words.", "Chair"), ("committee", "Q7 Words with no name.", "Q"), ("committee", "7. Words with no name.", "?"),
    ("committee", "The Parliamentary Under-Secretary of State for Health and Social Care: Words.", "The Parliamentary Under-Secretary of State for Health and Social Care"),
    ("committee", "Maroš Invented-Šample: Words.", "Maroš Invented-Šample"), ("committee", "Halving it: Words.", None), ("committee", "At 10:30 we met.", None),
    ("compilation", "Q. Words.", "Q"), ("compilation", "Q: Words.", "Q"), ("compilation", "Ms. Sample. Words.", "Ms. Sample"),
    ("compilation", "Press Secretary Invented P. Example. Words.", "Press Secretary Invented P. Example"), ("compilation", "Audience members. Words!", "Audience members"),
    ("compilation", "The President. Words.", "The President"), ("compilation", "The President said so.", None), ("compilation", "Wow. Words.", None),
    ("compilation", "Ms. Sample: Words.", "Ms. Sample"), ("compilation", "Invented Placeholder. He said so.", "?"), ("compilation", "Mr. Sample is here.", None),
    ("whitehouse", "Q    Words.", "Q"), ("whitehouse", "q Words.", "Q"), ("whitehouse", "QWords run on.", "Q"), ("whitehouse", "Q    (Inaudible) words.", "Q"),
    ("whitehouse", "MS. SAMPLE-EXAMPLE:  Words.", "MS. SAMPLE-EXAMPLE"), ("whitehouse", "THE PRESIDENT  Words.", "?"), ("whitehouse", "MS. SAMPLE; Words.", "?"),
    ("whitehouse", "QUESTION  Words.", "?"), ("whitehouse", "(Applause.) THE PRESIDENT:  Words.", "THE PRESIDENT"), ("whitehouse", "Quality matters.", None),
    ("hansard", "Several hon. Members", "Several hon. Members"), ("hansard", "Invented Member (Third Vale (West)) (LD)", "Invented Member"),
    ("hansard", "Q1. Invented Member (Invented North) (Lab)", "Invented Member"), ("hansard", "Invented Member said so.", None),
    ("plain", "[01:02:03] Laura Example: Words.", "Laura Example"), ("plain", "Laura Example (00:05): Words.", "Laura Example"),
    ("plain", "Reporter at the back: Words.", "Reporter at the back"), ("plain", "Unidentified speaker 2: Words.", "Unidentified speaker 2"), ("plain", "Look: words.", None),
])
def test_forms_of_label(layout, line, who):
    first = {"committee": "Chair: Go on.", "hansard": "Mr Speaker\nGo on.", "compilation": "Q. Go on.", "whitehouse": "Q    Go on.", "plain": "Host: Go on."}[layout]
    reading = interviews.read_transcript(f"{first}\n{line}\nMore words.", "text", lambda name: interviews.resolve(name, [PERSON], LABELS[layout]), layout)
    got = [t["label"] for t in reading.turns][1:]
    assert got == ([who] if who else [])


@pytest.mark.parametrize("label,who", [
    ("Invented Placeholder", PERSON), ("SIR INVENTED PLACEHOLDER (Lab)", PERSON), ("Placeholder", PERSON), ("The Prime Minister", PERSON), ("the prime minister.", PERSON),
    # a relative, a namesake or another office is somebody else
    ("Mrs. Placeholder", ""), ("DR. PLACEHOLDER", ""), ("Mr Placeholder", ""), ("INVENTED PLACEHOLDER JR.", ""), ("Dame Other Placeholder", ""),
    ("The Deputy Prime Minister", ""), ("Prime Minister", ""), ("Q", ""), ("?", ""),
])
def test_whose_label_it_is(label, who):
    assert interviews.resolve(label, [PERSON], {"The Prime Minister": PERSON}) == who


def test_a_title_with_the_surname_is_the_politician_when_the_entry_says_so():
    """As in a joint news conference: "President Placeholder. …", "Prime Minister Example. …"."""
    raw = write(session(8), "compilation", "p")[0].replace("The President. ", "President Placeholder. ")
    assert parse(raw, "html", labels=LABELS["compilation"], address=ADDRESS["compilation"])[0] == []
    statements, checked = parse(raw, "html", labels={"President Placeholder": PERSON}, address=ADDRESS["compilation"])
    assert checked.refused == "" and " ".join(texts(statements)) == words_of(session(8), "answers")


def test_a_bare_surname_is_nobodys_when_two_people_share_it():
    raw = "\n".join(f"Laura Example: ASKED {k}?\nPlaceholder: Invented answer {k}." for k in range(6))
    assert len(parse(raw, "text")[0]) == 6
    statements, checked = parse(raw + "\nOther Placeholder: ASKED a remark.", "text")
    assert statements == [] and "no turn by Invented Placeholder" in checked.refused


# ---------------------------------------------------------------- lines that are nobody's words

def between(layout, *extra, n=8):
    """A session with extra lines after the third answer, as text."""
    rows = [a + b for a, b in lines(session(n), layout)]
    at = next(i for i, x in enumerate(rows) if "answer 3c" in x) + 1
    return parse("\n".join(FRONT[layout] + rows[:at] + list(extra) + rows[at:] + BACK.get(layout, [])), "text", labels=LABELS[layout], address=ADDRESS[layout])


@pytest.mark.parametrize("layout,line", [
    ("committee", "The Prime Minister indicated assent."), ("committee", "Sitting suspended."), ("committee", "Sitting suspended for a Division in the House."),
    ("committee", "On resuming—"), ("committee", "[1] Note by the witness: the figure was 24%."), ("committee", "[Interruption.]"),
    ("hansard", "[Interruption.]"), ("hansard", "Share this specific contribution"), ("hansard", "Copy link"), ("hansard", "12.03 pm"), ("hansard", "Column 102"),
    ("compilation", "Invented Homes/Invented Prices and Other Subjects in the Invented News"), ("compilation", "[At this point, an aide spoke with the President.]"),
    ("whitehouse", "(The President leaves the invented room.)"), ("whitehouse", "(Applause.)"), ("whitehouse", "* * * *"),
])
def test_stage_lines_headings_and_buttons_are_not_speech(layout, line):
    statements, checked = between(layout, line)
    assert checked.refused == "" and not checked.left_out
    assert " ".join(texts(statements)) == words_of(session(8), "answers")


def test_words_after_a_heading_belong_to_nobody_until_a_name_is_given():
    late = "Invented words that stand under a heading with no label."
    statements, checked = between("compilation", "Invented Subject Heading", late)
    assert statements == [] and checked.refused == (                                                            # more than 1 in 50
        "for 1 of 18 turns it is not clear who is speaking (at most 1 in 50 may be unclear): no label after a heading or a note 1")
    statements, checked = between("compilation", "Invented Subject Heading", late, n=30)
    assert checked.refused == "" and not any(late in t for t in texts(statements))                              # 1 in 62: read, without those words
    assert len(statements) > 30


def test_a_whole_paragraph_in_bold_with_no_label_is_not_the_politicians():
    raw, fmt = write(session(30), "plain", "p")
    raw = raw.replace("says answer 3c.</p>", "says answer 3c.</p><p><strong>ASKED in bold by nobody in particular.</strong></p><p>Unlabelled words after it.</p>")
    statements, checked = parse(raw, fmt)
    assert checked.refused == "" and leaked(statements) == [] and not any("Unlabelled" in t for t in texts(statements))


def test_nothing_is_read_after_the_end():
    for layout, after in (("whitehouse", "THE PRESIDENT:  Words after the end."), ("compilation", "The President. Words after the closing block.")):
        raw, fmt = write(session(8), layout, "text")
        statements, checked = parse(raw + "\n" + after, fmt, labels=LABELS[layout], address=ADDRESS[layout])
        assert checked.refused == "" and " ".join(texts(statements)) == words_of(session(8), "answers")


def test_a_page_with_no_end_mark_cannot_lend_its_small_print_to_the_politician():
    turns = session(8, last_word="")[:-2] + [("asks", 8, ["ASKED last?"]), ("answers", 8, ["Invented last answer.", "We use cookies to improve this invented site."])]
    statements, checked = read(turns, "hansard", "p")
    assert checked.refused == "" and texts(statements)[-1] == "Invented last answer."


# ---------------------------------------------------------------- notes put into the text

@pytest.mark.parametrize("said,kept", [
    ("The invented Vice President Example [Sample; White House correction] knew.", "The invented Vice President Example knew."),
    ("They passed it [the bill] in May.", "They passed it [the bill] in May."),
    ("[They] will pay for it.", "[They] will pay for it."),
    ("We did 15 [16] million invented tests.", "We did 15 [16] million invented tests."),
    ("It is up by 23%.[1] Good.", "It is up by 23%. Good."),
    ("We won. [Laughter] Thank you. [Applause]", "We won. Thank you."),
    ("But if we—[inaudible]—can.", "But if we—can."),
    ("Waiting lists fell.—[Interruption.] They did.", "Waiting lists fell. They did."),
    ("They rose. [Hon. Members: “Hear, hear.”] They are down now.", "They rose. They are down now."),
    ("I spoke to him [Laura Example, Invented News]. Next.", "I spoke to him. Next."),
    ("Thank you.  (Laughter.)  It’s true, (inaudible) it is.", "Thank you. It’s true, it is."),
    ("(As interpreted.)  Good morning.", "Good morning."),
    ("I agree [Official Report, 3 March 2026; Vol. 1, c. 2.] with that.", "I agree with that."),
    ("[At this point, the invented slide was shown.]", ""),
    ("indicated assent.", ""),
])
def test_inserted_notes_go_and_short_clarifications_stay(said, kept):
    assert interviews.tidy(said) == kept


def test_a_raised_footnote_mark_does_not_change_a_figure():
    raw, fmt = write(session(8), "committee", "p")
    raw = raw.replace("That is an invented record.", "That is 4.2<sup>1</sup> per cent on the 16<sup>th</sup>.", 1)
    assert "That is 4.2 per cent on the 16th." in " ".join(texts(parse(raw, fmt, labels=LABELS["committee"], address=ADDRESS["committee"])[0]))


# ---------------------------------------------------------------- the gate

def exchange(answers, questions=None, layout="whitehouse"):
    questions = answers if questions is None else questions
    turns = [t for k in range(1, max(answers, questions) + 1) for t in (("asks", k, [f"ASKED {k}?"]), ("answers", k, [f"Invented answer {k}."])) if k <= {"asks": questions, "answers": answers}[t[0]]]
    return read(turns, layout, "text")


def test_at_least_five_turns_of_each():
    assert len(exchange(5)[0]) == 5
    assert exchange(4, 9)[1].refused == "only 4 usable turns by Invented Placeholder (at least 5 are needed)"
    raw = "THE PRESIDENT:  Invented words.\n(Pause for effect while an invented slide is shown.)\n" * 7 + "Q    ASKED?\nTHE PRESIDENT:  Yes.\nEND 1:00 P.M."
    assert parse(raw, "text", labels=LABELS["whitehouse"], address=ADDRESS["whitehouse"])[1].refused == "only 1 turns by the people asking (at least 5 are needed)"


def test_both_sides_must_be_found():
    statements, checked = exchange(8, 0)
    assert statements == [] and checked.refused == "no questioner's label was found"
    raw, fmt = write(session(8), "whitehouse", "p")
    statements, checked = parse(raw, fmt, labels={"PRESIDENT PLACEHOLDER": PERSON}, address=ADDRESS["whitehouse"])
    assert statements == [] and checked.refused.startswith("no turn by Invented Placeholder was found") and checked.counts["THE PRESIDENT"] == 8


def test_at_most_one_turn_in_ten_may_look_as_if_it_swallowed_a_question():
    turns = session(20)
    for k in (3, 7):
        turns[2 * k - 1] = ("answers", k, [f"They said, “Mr. President, you did it,” says answer {k}a."])
    statements, checked = read(turns, "whitehouse", "text")
    assert checked.refused == "" and checked.left_out == {"spoken to them, not by them": 2} and "Mr. President" not in " ".join(texts(statements))
    turns[21] = ("answers", 11, ["They said, “Thank you, Mr. President,” says answer 11a."])
    statements, checked = read(turns, "whitehouse", "text")
    assert statements == [] and checked.refused == (
        "3 of 20 turns under the label of Invented Placeholder look as if they hold somebody else's question: spoken to them, not by them 3")


def test_a_politicians_own_questions_cost_the_turn_but_do_not_discredit_the_labels():
    """In the first live run the rule about questions further on fired 13 times, and no label was lost at all."""
    turns = session(20)
    for k in (3, 6, 9, 12):
        turns[2 * k - 1] = ("answers", k, [f"We built them, says answer {k}a.", f"And what is it that they would ever have built, says answer {k}b?"])
    statements, checked = read(turns, "whitehouse", "text")
    assert checked.refused == "" and checked.left_out == {"asking a question further on": 4} and "answer 3a" not in " ".join(texts(statements))
    turns[29] = ("answers", 15, ["We built them, says answer 15a.", "And what is it that they would ever have built, says answer 15b?"])
    assert "5 of 20 turns" in read(turns, "whitehouse", "text")[1].refused       # one in five is too many, whatever the reason


@pytest.mark.parametrize("words,office,spoken_to", [
    ("Mr. President, what about it?", "president", True), ("Thank you, Mr. President.", "president", True), ("Madam Vice President, on homes.", "vice president", True),
    ("The President of Invented Land rang me.", "president", False), ("As President, I signed it.", "president", False),
    ("Prime Minister, is that right?", "prime minister", True), ("Thank you very much, Prime Minister. On homes.", "prime minister", True), ("But, Prime Minister, it fell.", "prime minister", True),
    ("Is that right, Prime Minister?", "prime minister", True), ("As Prime Minister, I set out five invented aims.", "prime minister", False),
    ("I met Prime Minister Example, and the Prime Minister of Invented Land.", "prime minister", False), ("When I became Prime Minister, it was 9%.", "prime minister", False),
    ("Sir Invented, on homes.", "prime minister", True), ("Thank you, Mr Placeholder. On homes.", "prime minister", True), ("The Placeholder plan, as they call it, works.", "prime minister", False),
])
def test_words_spoken_to_the_politician(words, office, spoken_to):
    assert interviews.speaks_to(words, PERSON, {office}) is spoken_to


def test_in_the_chamber_members_speak_of_the_prime_minister():
    for words in ("Will the Prime Minister visit?", "On homes, does the Prime Minister agree?", "I thank the Prime Minister for that."):
        assert interviews.speaks_to(words, PERSON, {"prime minister"}, chamber=True) and not interviews.speaks_to(words, PERSON, {"prime minister"})
    for words in ("When she was the Prime Minister, it rose.", "I thank the Prime Minister of Invented Land.", "The previous Prime Minister did not."):
        assert not interviews.speaks_to(words, PERSON, {"prime minister"}, chamber=True)


def test_the_report_gives_labels_and_counts_and_no_text():
    turns = session(8)
    _, checked = read(turns, "committee", "p", lose={2, 4, 6, 8, 10})
    assert checked.refused
    line = checked.refused + " " + interviews.tally(checked.counts)
    assert "The Prime Minister 8" in line and "ASKED" not in line and "homes" not in line
    assert interviews.tally(interviews.Counter({"Q": 9, "THE PRESIDENT": 8, "AIDE": 1, "MS. SAMPLE": 1})) == "Q 9, THE PRESIDENT 8 and 2 other labels (2)"


# ---------------------------------------------------------------- one person speaking

SPEECH = ["Invented words to open the speech.", "We built 200,000 invented homes.", "And we will build more of them."]


def test_a_real_speech_may_be_marked_sole_speaker():
    for raw, fmt in (("\n\n".join(SPEECH), "text"), (page("".join(f"<p>{x}</p>" for x in ["Invented Speech Title", *SPEECH])), "html"),
                     ("\n\n".join(["Invented Placeholder: " + SPEECH[0], *SPEECH[1:]]), "text")):
        statements, checked = parse(raw, fmt, sole_speaker=True)
        assert checked.refused == "" and " ".join(texts(statements)) == " ".join(SPEECH) and {s["speaker"] for s in statements} == {PERSON}
        assert parse(raw, fmt)[0] == []                                          # without the mark, words with no questioner are nobody's


@pytest.mark.parametrize("line", ["Q  ASKED something?", "Q. ASKED something?", "Q12 ASKED something?", "12. Invented Member: ASKED something?", "Laura Example: ASKED something?",
                                  "Question: ASKED something?", "Reporter: ASKED something.", "Prime Minister, ASKED something?", "Thank you, Mr. President. ASKED something."])
def test_sole_speaker_is_refused_when_anybody_asks_a_question(line):
    statements, checked = parse("\n\n".join([*SPEECH, line, "Invented words again."]), "text", sole_speaker=True)
    assert statements == [] and checked.refused.startswith("`sole_speaker` is set, but")


def test_sole_speaker_needs_one_name():
    assert "exactly one name" in parse("\n\n".join(SPEECH), "text", speakers=(PERSON, "Invented Other"), sole_speaker=True)[1].refused


# ---------------------------------------------------------------- the date on the page

@pytest.mark.parametrize("layout,front,entry,problem", [
    ("committee", ["Tuesday 24 November 2026", "Ordered by the House of Commons to be published on 26 November 2026."], "2026-11-24", ""),
    # the trap: the list of transcripts gave the day of publication
    ("committee", ["Tuesday 24 November 2026", "Ordered by the House of Commons to be published on 26 November 2026."], "2026-11-26", "the page gives 24 November 2026, but the entry says 26 November 2026"),
    ("committee", ["Ordered by the House of Commons to be published on 26 November 2026."], "2026-11-24", "the page gives 26 November 2026"),
    ("hansard", ["Next sitting day: 25 November 2026", "Volume 999: debated on Tuesday 24 November 2026"], "2026-11-24", ""),
    ("hansard", ["Next sitting day: 25 November 2026", "Volume 999: debated on Tuesday 24 November 2026"], "2026-11-25", "the page gives 24 November 2026"),
    ("compilation", ["Administration of Invented Placeholder, 2026", "November 24, 2026"], "2026-11-24", ""),
    ("compilation", ["Administration of Invented Placeholder, 2026", "November 24, 2026"], "2025-11-24", "the page gives 24 November 2026"),
    ("whitehouse", ["Issued on: November 25, 2026", "Remarks in Press Briefing | November 24, 2026"], "2026-11-24", ""),
    ("whitehouse", ["Issued on: November 25, 2026", "Remarks in Press Briefing | November 24, 2026"], "2026-11-25", "the page gives 24 November 2026"),
    ("whitehouse", ["NOVEMBER 24, 2026"], "2026-11-24", ""), ("whitehouse", ["For Immediate Release", "November 24th, 2026"], "2026-11-23", "the page gives 24 November 2026"),
    ("plain", ["Invented interview"], "2026-11-24", ""),                         # no date to compare: prepare() says so in the report
])
def test_the_entry_must_have_the_date_of_the_page(layout, front, entry, problem):
    rows = [a + b for a, b in lines(session(5), layout)]
    rows[-1] += " We met on 1 March 2020."                                       # dates in what is said do not count
    raw = "\n".join(front + rows).replace("ASKED with an invented remark first, number 1,", "ASKED since 5 July 2024, number 1,")
    reading = interviews.read_transcript(raw, "text", lambda name: interviews.resolve(name, [PERSON], LABELS[layout]), layout)
    got = interviews.date_problem(reading, entry)
    assert got.startswith(problem) if problem else got == ""


def test_the_title_of_the_page_can_give_the_date():
    raw = page("<p>Q  ASKED?</p><p>THE PRESIDENT:  Words.</p>", title="Remarks | November 24, 2026 &ndash; The Invented House")
    reading = interviews.read_transcript(raw, "html", lambda name: interviews.resolve(name, [PERSON], LABELS["whitehouse"]), "whitehouse")
    assert interviews.page_dates(reading) == ["2026-11-24"]


# ---------------------------------------------------------------- Parliament's data service

def from_data(items, **kw):
    own = lambda name: interviews.resolve(name, [PERSON], LABELS["hansard"])  # noqa: E731
    reading = interviews.read_hansard_data(json.dumps(answer(items, **kw)), own, {"77": PERSON}, ADDRESS["hansard"])
    checked = interviews.check_turns(reading, [PERSON], LABELS["hansard"])
    return ([] if checked.refused else interviews.statements_from(checked.turns)), checked, reading


def test_the_data_service_names_the_speaker_of_every_contribution():
    turns = session(8)
    statements, checked, reading = from_data(debate(turns))
    assert checked.refused == "" and reading.certain and reading.dated == DAY
    assert " ".join(texts(statements)) == words_of(turns, "answers") and checked.counts["The Prime Minister"] == 8
    assert statements[0]["context"]["label"] == "Invented Member" and statements[0]["context"]["text"].startswith("ASKED")
    # the contributions can sit in a debate inside the debate
    nested = {"Overview": {}, "Navigator": [], "Items": debate(turns), "ChildDebates": []}
    assert texts(from_data([], children=[nested])[0]) == texts(statements)


def test_the_records_own_words_are_nobodys_even_under_a_members_number():
    extra = [contribution(77, "The Prime Minister", "Invented heading\r\n\r\n<em>The following is an invented editorial line.</em>\r\n\r\nWe hired 40,000 invented nurses.—[<em>Interruption.</em>]"),
             contribution(None, None, "<em>Several hon. Members rose—</em>"), contribution(None, "Hon. Members", "Hear, hear.")]
    statements, checked, _ = from_data(debate(session(8)) + extra)
    assert checked.refused == "" and texts(statements)[-1] == "We hired 40,000 invented nurses."
    assert not any("heading" in t or "editorial" in t or "Hear" in t for t in texts(statements))


def test_number_and_printed_name_must_agree():
    items = debate(session(30))
    asked = next(i for i, x in enumerate(items) if "ASKED number 9" in x["Value"])
    for change in ({"MemberId": 77}, {"AttributedTo": "The Prime Minister"}, {"MemberId": None, "AttributedTo": None}):
        changed = [*items[:asked], {**items[asked], **change}, *items[asked + 1:]]
        statements, checked, _ = from_data(changed)
        assert checked.refused == "" and leaked(statements) == [] and sum(t["who"] is None for t in checked.turns) == 1
    few = debate(session(8))
    few[5] = {**few[5], "MemberId": None, "AttributedTo": None}
    assert "not clear who is speaking" in from_data(few)[1].refused              # 1 turn in 17 is more than 1 in 50
    assert "no turn by" in from_data([{**x, "MemberId": None} for x in items])[1].refused


def test_answers_that_cannot_be_used():
    own = lambda name: ""  # noqa: E731
    for raw, why in (("<html>", "not JSON"), ("[]", "no list of contributions"), ('{"Items": null}', "no list of contributions"),
                     (json.dumps(answer([], ident="11111111-0000-4000-8000-000000000000")), "another debate")):
        with pytest.raises(interviews.NeedsTranscript, match=why):
            interviews.read_hansard_data(raw, own, {}, ADDRESS["hansard"])


def test_the_address_of_the_data():
    base = "https://hansard-api.parliament.uk/debates/debate/"
    assert interviews.data_address(ADDRESS["hansard"]) == base + "00000000-0000-4000-8000-000000000000.json"
    assert interviews.data_address("https://hansard.parliament.uk/commons/2026-11-24/debates/26112400000002/Engagements") == base + "26112400000002.json"
    assert interviews.data_address("https://hansard.parliament.uk/commons/2026-11-24") == ""


def test_every_reason_for_refusal_is_one_line():
    source = open(interviews.__file__, encoding="utf-8").read()
    assert not re.search(r"refused = f?\"[^\"]*\\n", source)
