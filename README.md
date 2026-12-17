# Setlist API Reconciliation Agent

This script fetches a tour setlist, matches each entry against the song catalog, and writes `matched_setlists.csv`. Python resolves the clear matches. An OpenAI model judges only the titles that remain.

The two sample shows contain **10 setlist entries**. Python resolves six, and one OpenAI request covers the other four. The included report comes from a live run and has **11 rows**, because "Desert Rain / Ocean Avenue" includes two catalog works.

| Result | Rows | Meaning and example |
|---|---:|---|
| Exact | 7 | The normalized title is in the catalog. "Midnight In Tokyo" is CAT-002. Both songs in the medley also qualify. |
| High | 1 | The model matched it and the wording supports it. "Velocity (Extended Jam)" is CAT-007. |
| Review | 1 | A person should check it before any claim. "Tokyo (Acoustic)" is linked to CAT-002. |
| None | 2 | No supported match was found in the supplied catalog. "Wonderwall" and "Smsls Lk Tn Sprt" are covers outside the catalog. |

The included live run flagged "Tokyo (Acoustic)" for review. Another run missed it. I added a fallback for empty model matches and tested it offline. After removing parenthetical notes, a single alphabetic word of at least five letters must appear as a whole word in exactly one catalog work. That work must also have an exact match on the same tour. "Midnight In Tokyo" at the Fillmore supplies that evidence. The fallback can only suggest Review. A reviewer still needs to confirm the composition.

## Use cases

Royalty teams can use the report to claim live performances of controlled songs and to see which entries need a person to check them. Each example below is covered by an automated test.

| Setlist entry | Result | Why |
|---|---|---|
| "Midnight In Tokyo" | CAT-002, Exact | Only the capitalization differs from the catalog. |
| "Desert Rain / Ocean Avenue" | CAT-004 and CAT-005, Exact, on two rows | Both songs in the medley are catalog titles. |
| "Tokyo (Acoustic)" | CAT-002, High or Review | The model links a partial title and ignores the note. |
| "Shttrd Glss" | CAT-003, High | The misspelling is close to the catalog title. |
| "Dsrt Rain / Tokyo" | CAT-004 and CAT-002, High | The model resolves a medley that code cannot. |
| "Wonderwall" | None | It is a cover. If the model suggests "Blue Monday", the match becomes Review. |
| "Neon Dreams / Wonderwall", with the model suggesting "Neon Nights" | CAT-012 and CAT-001, both Review | "Neon Dreams" cannot support a match to a different title. |
| "Neon Dreams" when two catalog works share that title | None, Review | The title alone cannot identify the work. |
| A blank title in the feed | Skipped with a warning | The rest of the report is still written. |
| OpenAI returns HTTP 503 | Up to three attempts | A failed batch gets Review if another batch succeeds. If all batches fail, the run stops and preserves the previous report. |

## Run the script

You need Python 3.9+ and an OpenAI API key. There are no packages to install. The commands below are for zsh on macOS.

**1. Open the project folder** in Terminal. It should contain `reconcile.py` and `catalog.csv`.

**2. Run the reconciliation.** Paste this block, then paste your key at the prompt and press Return. The key stays invisible.

```zsh
(
  read -rs 'OPENAI_API_KEY?Paste your full API key: '
  printf '\n'
  export OPENAI_API_KEY
  python3 reconcile.py --tour-url 'https://gist.githubusercontent.com/makheersingh/9920ca65e219e0a9b41fbf3610d79ac6/raw'
)
```

If the key is already in your environment, run the `python3` line alone. Expected output:

```text
Resolved by code: 6/10 setlist entries.
Unique titles needing fuzzy matching: 4.
Wrote 11 rows to matched_setlists.csv.
```

Model judgments can vary between runs. For example, "Tokyo (Acoustic)" may return as `High` or `Review`. Compare the report with the table above. The row count alone does not prove the matches are right.

Options: `--catalog`, `--output` and `--model` change the input file, report file and OpenAI model.

**3. Run the tests (optional).** They need no API key or network connection. They use fixed model responses to verify the reconciliation logic independently of changes in model behavior.

```zsh
python3 -m unittest
```

## Process orchestration

I used a hybrid workflow: Python controls every step, and the model gets one focused prompt per batch. The steps are always the same, so an agent that chooses its own tools would add cost and unpredictability without adding information. A second model call to check the first would not be independent evidence, so Python does the checking.

1. **Fetch and flatten.** Python walks through `data.shows` and turns each setlist entry into one record with its show's date and venue.
2. **Match in code.** Python looks up each title in the catalog.
3. **Ask the model.** Unresolved titles go to OpenAI with the catalog, in batches of up to 25.
4. **Check and write.** Python validates the answers, lowers unsupported confidence, and writes one row per matched song.

**Tool choice.** The standard library covers HTTP, CSV and JSON, so reviewers have nothing to install. I chose OpenAI because its structured outputs can enforce a strict schema. The default model is `gpt-6-luna`, a low-cost current model.

## Logic and inference

| Python decides | The model decides |
|---|---|
| Exact titles, ignoring case and extra spaces | Whether “Tokyo” plausibly refers to “Midnight in Tokyo” on the first pass |
| Medleys where every song is a catalog title | Medleys with abbreviated, misspelled or outside songs |
| Which IDs and labels are valid | Whether an unmatched title is a cover |
| Whether a `High` match has supporting wording | Whether a match deserves `High` or `Review` |
| After an empty model result, flag a single word of at least five letters for `Review` only if it appears in exactly one catalog work and that work matched exactly elsewhere on the tour. | Return an empty list when the title alone provides too little evidence. |

**Cost and speed.** The code step removes **60% of the sample entries** from the model's workload. Repeated titles are sent once and reused across shows, while every performance keeps its own row.

## Medleys and false positives

**Medleys.** When every song in a medley is a catalog title, Python resolves it directly to avoid an unnecessary model request. If any song is not found, the entire medley goes to the model so it can evaluate each song in context.

For the model step, each title gets a temporary key such as `track_1`, and the model must return a list for every key. A list can hold several matches, so one entry can produce several rows, each keeping the original title. Joining by key means a change in response order cannot move a match to another track. A song repeated within one medley is reported once.

**False positives.** There are three layers of protection:

1. The prompt says that a cover missing from the catalog has no match, and that a shared mood, era or common word is not enough.
2. The schema limits the model to real catalog IDs and to `High` or `Review`. It may return an empty list.
3. Python compares the two titles. If they share no word of four or more letters and their spelling is not similar, `High` becomes `Review`. In a medley, a song that is already an exact catalog title cannot support a match to a different title.

The third layer exists because an earlier run matched "Wonderwall" to "Blue Monday" with `High` confidence. That ID was valid, so schema checks alone could not catch it. The check has limits. It flags a correct initialism such as "PCH" for review, and it can miss a different song with a similar title, such as "Neon Lights" and "Neon Nights".

I selected 0.6 as an initial similarity threshold for flagging weak matches. Before production deployment, I would calibrate it and the shared-word rule against historical reconciliation decisions to measure false positives and missed matches.

## Conflicts and exceptions

The tour feed is trusted for what was played, and the catalog for which IDs exist. The model only proposes links between them.

| Problem | Response |
|---|---|
| A show or title is missing required data | Skip that record, print a warning, and keep going |
| HTTP 408, 429, 500, 502, 503 or 504, or a dropped connection | Try up to three times, with increasing waits |
| One AI batch fails or returns invalid data | Mark its titles `None` / `Review` and keep the other results |
| Every AI batch fails, or the API key is missing | Stop without writing a report |
| The model omits a catalog title found in a medley, even one with a note such as (Reprise) | Add it as `Review` |
| The model returns more matches than the entry has songs | Mark them all `Review` |
| Two catalog works share a title | Withhold the ID and mark the row `Review` |
| The catalog has a missing title or duplicate ID | Stop, because every match depends on it |

The report is written to a temporary file and replaces the old one only when complete. After a failed run, any existing report is from an earlier run. Skipped records appear only in the warnings, so check those before treating a report as complete.

## Scalability and format changes

**Ten times the volume.** With simulated model responses, repeating the sample ten times produced 110 rows from 100 entries with one model request. A run with 100 distinct unresolved titles used four requests. I have not measured live speed or accuracy at that volume. Batches run one after another, so parallel requests would be the next step.

**A larger catalog.** Every request includes the full 15-song catalog. For thousands of songs, I would first shortlist likely candidates for each title, then measure how often the shortlist contains the right song.

**Format changes.** Extra fields are ignored. Medleys can use `/`, `>`, `&`, `+`, commas or semicolons. The catalog can be standard CSV or the supplied export, which quotes each whole row. A renamed required field needs a code change, and the script stops or prints warnings instead of guessing.
