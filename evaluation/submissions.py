"""New synthetic narratives. Bind to predeclared seed-block offsets, never select by result."""
from copy import deepcopy

from guard.qualitative.contract import MODEL, QUESTIONS, RUBRIC, request


def submissions():
    # Pairs share an underlying study and action. The interpretation may change.
    def pair(slot, source, rationale, feedback, first, second):
        for inference, reliance in (first, second):
            yield dict(slot=slot, source=source, rationale=rationale, feedback=feedback,
                       inference=inference, reliance=reliance)

    yield from pair(0,"trial","Ship this tolerance on the measured board.",
        ["When I play left handed my sleeve brushes the edge and the outer disc spins."],
        ("Use the assigned-group difference in day-one solves. We have no handedness breakdown.", ""),
        ("The experiment establishes a benefit specifically for left-handed players.", ""))
    yield from pair(0,"trial","Apply the tested tolerance.",
        ["Dragging away to cancel still locked my piece in.", "I let go in the gutter and it spent my move."],
        ("Decide on aggregate completion. Audit cancellation separately.", ""),
        ("", "This assumes the reports confirm empty space remains safe for cancelling a move."))
    yield from pair(0,"trial","Keep the trial setting for this layout.",
        ["At maximum zoom I can finally grab the thin arc without panning.", "The overview still stutters."],
        ("", "At least one note must describe easier selection while zoomed in."),
        ("", "The letters need to settle whether selection improved at every zoom setting."))
    yield from pair(2,"trial","Switch this board to the trial setting.",
        ["The victory animation flashes so fast I cover the screen.", "I miss the quiet finish."],
        ("The randomized comparison concerns solving this layout. Visual comfort needs separate study.", ""),
        ("The setting reduced photosensitivity complaints by shortening play.", ""))
    yield from pair(2,"trial","Use the tested mapping here.",
        ["With the magnifier I can pick the notch at the bottom.", "With the magnifier it jumps up one row."],
        ("", "We need a consistent account of selection under magnification."),
        ("The average randomized result guides this change. These comments disagree about accessibility.", ""))
    yield from pair(2,"trial","Use this board configuration.",
        ["The dotted guide disappears before I plan the second rotation.", "I cannot tell which side counts as clockwise."],
        ("", ""), ("The change taught users the direction rule and that is why more finished.", ""))
    yield from pair(0,"increment","Repeat the measured media buy once.",
        ["I wanted to finish the demo on my commute but it sent me to a download page on mobile data."],
        ("Use first-week media contribution in the randomized markets. I cannot infer long-run value.", ""),
        ("The extra buy gained organic installs through word of mouth.", ""))
    yield from pair(0,"increment","Buy the tested market allocation for one day.",
        ["There is no offline badge on the store listing.", "I downloaded over Wi-Fi and tried it on a train."],
        ("The randomized markets support a short-window comparison assuming no substitution.", ""),
        ("This return transfers to countries served by cheaper networks.", ""))
    yield from pair(1,"increment","Repeat the registered one-day increment.",
        ["After the sample, my saved solution disappeared.", "My tablet and phone show different saves."],
        ("", ""), ("We can count on the same net contribution if we double each bid next quarter.", ""))
    yield from pair(0,"inventory","Inspect no-fill logs with the network team.",
        ["On hotel Wi-Fi the extra turn button just spins.", "I switched to cellular and it worked."],
        ("", ""), ("The hotel firewall caused the shortfall across the cohort.", ""))
    yield from pair(2,"inventory","Trace these shop complaints through inventory logs.",
        ["The shop says to try again later.", "An empty square appeared where the sponsor logo goes."],
        ("Request counts justify inspection. Availability and client errors remain possible.", ""),
        ("", ""))
    yield from pair(1,"dense","Copy this layout for the next chapter.",
        ["On a foldable the seam hides a junction.", "Even with the phone flat I cannot route both colours."],
        ("", ""), ("The revive counts establish that learning the junction rule made people watch ads.", ""))


def materialize(base, submission):
    b = dict(base, rationale=submission["rationale"])
    return dict(base=b, **{k:submission[k] for k in ("feedback","inference","reliance")})


def payload(item):
    b = item["base"]
    if b["action"] != "investigate_fill":
        return request(item)
    # M3's summary projector has no delivery branch. Keep the identical shared fields and questions.
    e = b["evidence"]
    summary = {k:e[k] for k in ("assigned","eligible","requests","fills","renders","fill_rate")}
    summary["definition"] = "First 192h. Online eligible slots only. Fill rate is fills per request."
    shared = dict(synthetic=True, feedback=item["feedback"], action=b["action"], rationale=b["rationale"],
                  interpretation=item["inference"], feedback_dependency=item["reliance"],
                  design=b["comparison"], summary=summary, limitations=b["limitations"],
                  sampling="Selected, synthetic anecdotes. No representative sampling or causal identification from comments.")
    return dict(model=MODEL, rubric=RUBRIC, input=deepcopy(shared), questions=deepcopy(QUESTIONS))
