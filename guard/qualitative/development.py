"""Handwritten synthetic submissions paired with frozen M2 quantitative checks."""


def examples(records):
    # Titles join development narratives to source records only. Neither routing
    # nor the provider consumes the join key, case number or author judgments.
    sources = {r["demo"]["case"]: r for r in records}

    def case(source, rationale, *comments, inference="", reliance=""):
        row = {k: v for k, v in sources[source].items() if k != "demo"}
        row["rationale"] = rationale
        return dict(base=row, feedback=list(comments), inference=inference, reliance=reliance)

    yield "d01", case("Dense board", "Repeat this layout on the next chapter for more revives.",
                     "I aimed for the blue ring and its neighbour lit up. Twice.",
                     "It works when I use a stylus, but my thumb catches the next one.")
    yield "d02", case("Dense board", "Use another board like this one to encourage retries.",
                     "My moves land where I want. I keep trapping the last piece.",
                     "I get to the fourth turn and cannot see a way back to the centre.")
    yield "d03", case("Dense board", "Repeat the board because players seem to enjoy the extra lives.",
                     "The movie ended and it asked me to watch another to get my heart.",
                     "I only wanted to try again. Why do I have to sit through that?")
    yield "d04", case("Dense board", "Reuse the layout. The extra attempts might be part of its appeal.",
                     "The tiny circles keep taking the wrong move.",
                     "The circles work fine. I need a hint for the final sequence.")
    yield "d05", case("Missing distances", "Copy this pattern for the next set of puzzles.",
                     "Nice colours.", "Can we have music from the old version?")
    yield "d06", case("Missing distances", "Replicate the challenge to encourage more rewarded views.",
                     "The first ring keeps lighting up when I touch the one behind it.",
                     "Can't say which one I hit. Everything overlaps.")
    yield "d07", case("Dense board", "Repeat the harder layout.",
                     "I lost the last heart before I understood the rule.",
                     inference="The high view count proves the extra thinking caused players to stay longer.")

    trial = "Hitbox trial"
    yield "d08", case(trial, "Enable forgiveness on the tested board.",
                     "I pressed between two pieces and it chose the one I meant.",
                     inference="The gain means this change will also prevent exits on every other board and device.")
    yield "d09", case(trial, "Use the tested setting here.",
                     "Several rings are easier to select now.", "I still wish the music were quieter.",
                     inference="Random assignment supports an average completion gain on this board over 24 hours.")
    yield "d10", case(trial, "Enable this setting for the tested board.",
                     "I meant to take the outer ring. It picked the inner one before I could correct it.",
                     "It snapped to a different piece and used up my turn.",
                     reliance="This rollout depends on the reports supporting that the wider area preserves intended moves.")
    yield "d11", case(trial, "Enable forgiveness on this board.",
                     "It finally picks the ring I point at.", "Now the ring next door takes my move.",
                     reliance="We rely on these reports to settle whether the new snapping behaviour is acceptable.")
    yield "d12", case(trial, "Enable this version on the tested board.",
                     "It's easier to pick one of two rings that touch now.", "The next chapter looks pretty.",
                     reliance="We need these reports to show that choosing adjacent pieces is easier on this board.")
    yield "d13", case(trial, "Use the tested setting here based on the randomized outcomes alone.",
                     "The evening music makes me sleepy.", "Where did the settings menu go?")
    yield "d14", case("Controlled scale", "Run the tested daily budget once in the same markets.",
                     "I thought I could play the last move. The store popped up instead.",
                     inference="The experiment proves that these users will repay acquisition costs in every future market.")
    yield "d15", case("Above cap", "Raise this creative's daily spend to the requested total.",
                     "I installed it to finish that board, but the game starts somewhere else.",
                     inference="The historical return guarantees the same return on the extra spend.")
    yield "d16", case("Controlled scale", "Run the tested increment for one day in the same markets only.")
