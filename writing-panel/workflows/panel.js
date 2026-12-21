export const meta = {
  name: 'writing-panel',
  description: 'Review a frozen text with cold readers and a rule checker, mark and edit its language, or compare old and new wording blind',
  whenToUse: 'Run by the writing-panel skill. Modes: review (one agent per seat plus a rule checker), mark (one agent per language marker), edit (one language editor), compare (one fresh reader).',
  phases: [
    { title: 'Read', detail: 'review: one cold reader per seat' },
    { title: 'Check', detail: 'review: one rule checker' },
    { title: 'Mark', detail: 'polish: readers mark where the reading stumbled' },
    { title: 'Edit', detail: 'polish: one language editor proposes wording' },
    { title: 'Compare', detail: 'one fresh reader, blind old against new' },
  ],
}

const A = typeof args === 'string' ? JSON.parse(args) : (args || {})
const list = (xs) => (Array.isArray(xs) ? xs : [])

function seatBlock(seat) {
  return [
    `Your seat: ${seat.who}`,
    seat.believes ? `What you believe coming in: ${seat.believes}` : '',
    seat.reads ? `How you read it: ${seat.reads}` : '',
  ].filter(Boolean).join('\n')
}

// ---------------------------------------------------------------- review

const READER_SCHEMA = {
  type: 'object',
  properties: {
    said_back: { type: 'string', description: 'Two or three sentences, in your own words: what this is, and what you or your institution would gain from it. Write what came across, not what you think was intended.' },
    written_for: { type: 'string', description: 'Who the page seems to be written for, and what in the text makes you think so.' },
    asks_of_me: { type: 'string', description: 'What the page asks you to do or decide. Say "nothing I could find" if that is the case.' },
    would_act: { type: 'boolean', description: 'Would you take the next step the page asks for or implies?' },
    would_act_why: { type: 'string' },
    unanswered_questions: { type: 'array', items: { type: 'string' }, description: 'Questions a person in your seat arrives with that the page does not answer. Most pressing first.' },
    findings: {
      type: 'array',
      maxItems: 8,
      items: {
        type: 'object',
        properties: {
          quote: { type: 'string', description: 'The exact sentence or phrase, copied character for character from the text. For something missing, the sentence nearest to where it belongs, or an empty string.' },
          kind: { type: 'string', enum: ['lost me', 'do not believe it', 'missing', 'reads oddly', 'could go'] },
          problem: { type: 'string', description: 'What goes wrong for you as this reader, in one or two sentences.' },
          direction: { type: 'string', description: 'Which way a fix lies, in a few words. Not replacement wording.' },
        },
        required: ['quote', 'kind', 'problem', 'direction'],
      },
    },
    extra_answers: {
      type: 'array',
      items: {
        type: 'object',
        properties: { question: { type: 'string' }, answer: { type: 'string' } },
        required: ['question', 'answer'],
      },
    },
  },
  required: ['said_back', 'written_for', 'asks_of_me', 'would_act', 'would_act_why', 'unanswered_questions', 'findings', 'extra_answers'],
}

function readerPrompt(seat) {
  const extra = list(A.extra_questions)
  return `You are reading one document as one particular reader. Stay in that seat: answer as that person would, from what the page says. Do not answer as a writing reviewer, and do not fill gaps with what you happen to know about the subject.

${seatBlock(seat)}

Read the file at ${A.text_path} once, start to finish, the way that reader would. Read nothing else: no other file, no search. You are reading cold on purpose, and background would spoil the test. Nobody has told you what the page is meant to say, and that is deliberate.

Then report what happened to you as that reader:

1. Say back what the page told you: what this is, and what you or your institution would gain. If you could not tell, say that.
2. Say who the page seems written for.
3. Say what it asks of you, and whether you would take that step, and why.
4. List the questions you arrived with that the page did not answer.
5. List up to eight places where the page lost you, where you stopped believing it, where something you needed is missing, where the wording reads oddly, or where a passage could go without loss. Most serious first. Quote the exact words from the text: your quotes are checked against the file by a script, and a quote that is not there is thrown out.
${extra.length ? `6. Answer each of these as the same reader, and return them in extra_answers with the question repeated word for word:\n${extra.map((q) => `   - ${q}`).join('\n')}` : '6. There are no extra questions; return an empty extra_answers list.'}

Do not give a score, a grade or a rating. Do not rewrite passages; say what is wrong and which way a fix lies. Fewer honest findings are better than eight stretched ones: if the page worked for you, say so and return few findings.`
}

const CHECK_SCHEMA = {
  type: 'object',
  properties: {
    rule_findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          rule: { type: 'string', description: 'The rule, as written in your instructions.' },
          quote: { type: 'string', description: 'The exact words from the text that break it.' },
          problem: { type: 'string' },
        },
        required: ['rule', 'quote', 'problem'],
      },
    },
    source_findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          quote: { type: 'string', description: 'The exact sentence from the text making the claim.' },
          problem: { type: 'string', description: 'No source given, the source says less than the sentence, or you could not find the source in the files you were given.' },
          checked_against: { type: 'string', description: 'Which file and entry you compared it with, or "nothing to check against".' },
        },
        required: ['quote', 'problem', 'checked_against'],
      },
    },
    coverage: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          item: { type: 'string' },
          stated: { type: 'boolean' },
          quote: { type: 'string', description: 'The sentence that states it, copied exactly, or an empty string.' },
        },
        required: ['item', 'stated', 'quote'],
      },
    },
    could_not_check: { type: 'array', items: { type: 'string' } },
  },
  required: ['rule_findings', 'source_findings', 'coverage', 'could_not_check'],
}

function checkerPrompt() {
  const rules = list(A.rules)
  const files = list(A.rule_files)
  const terms = list(A.terms)
  const sayBack = list(A.say_back)
  return `You are the rule checker for a writing review. You check facts about a text; you do not give opinions on its style and you do not score it. Other agents are reading it as readers, so leave taste to them.

The text is the file at ${A.text_path}. The document's panel file, with its purpose page and rules, is at ${A.panel_path}; read it for context.

Check four things and report only what you can show with a quote copied exactly from the text.

1. Rules. For each rule below, find every place the text breaks it.
${rules.length ? rules.map((r) => `   - ${r}`).join('\n') : '   (No rules were given.)'}

2. Terms. Each term below has a rule about where it may appear. Find each occurrence and report those that break the term's rule.
${terms.length ? terms.map((t) => `   - "${t.term}": ${t.rule}`).join('\n') : '   (No terms were given.)'}

3. Sources. For each sentence that states a fact about the world (a figure, a finding, what a country or institution did), check that it cites a source and that the sentence claims no more than the source supports. Use these files: ${files.length ? files.join(', ') : '(none given)'}. If a source is not in those files, say you could not check it; do not rely on memory of what a report says.

4. Coverage. The purpose page says a reader should be able to say each of these after reading. For each, say whether the text states it, and quote where.
${sayBack.length ? sayBack.map((s) => `   - ${s}`).join('\n') : '   (No list was given; return an empty coverage list.)'}

List under could_not_check anything you were asked to check and could not. An empty list of findings is a fine answer if the text is clean.`
}

// --------------------------------------------------------------- compare

const COMPARE_SCHEMA = {
  type: 'object',
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          pick: { type: 'string', enum: ['A', 'B', 'no difference'] },
          why: { type: 'string', description: 'One sentence, as the reader.' },
          meaning_differs: { type: 'boolean', description: 'True if the two versions say different things, not the same thing in different words.' },
          meaning_note: { type: 'string', description: 'What differs, or an empty string.' },
        },
        required: ['id', 'pick', 'why', 'meaning_differs', 'meaning_note'],
      },
    },
  },
  required: ['verdicts'],
}

function comparePrompt() {
  const pairs = list(A.pairs)
  return `You are one particular reader, comparing two versions of passages from a document.

${seatBlock(A.seat || { who: 'a careful general reader' })}

For each pair, version A and version B are two wordings of the same passage. You are not told which is newer, and the order is mixed from pair to pair. Pick the one this reader would understand faster and believe more, or say "no difference" when neither is better. "No difference" is a real answer; use it whenever you would be guessing.

Do not prefer a version because it is longer, more careful, more hedged or more polished. Prefer the one that is plainer and that you would trust. Say separately whether the two versions mean different things.

Where a version reads "(this passage is absent)", the choice is between having the other version's passage and not having it. The context line, when present, is the passage just before, and is the same in both. Where the two versions are one paragraph that differs in a single place, read each paragraph through and judge how it reads across that place.

${A.pairs_path
    ? `The pairs are in the file at ${A.pairs_path}. Read that file and no other file. It is a list of ${A.pair_count || 'several'} entries; each has an "id", version "a", version "b" and, for some, "context".`
    : pairs.map((p) => `### Pair ${p.id}${p.context ? `\nContext (same in both): ${p.context}` : ''}\n\nVersion A:\n${p.a}\n\nVersion B:\n${p.b}`).join('\n\n')}

Return one verdict per pair, with the pair's id exactly as given.`
}

// ---------------------------------------------------------------- polish

const MARK_SCHEMA = {
  type: 'object',
  properties: {
    read_smoothly: { type: 'boolean', description: 'True if the page as a whole read smoothly for this reader.' },
    marks: {
      type: 'array',
      maxItems: 15,
      items: {
        type: 'object',
        properties: {
          quote: { type: 'string', description: 'The exact words from the text, a sentence or less, copied character for character.' },
          kind: { type: 'string', enum: ['read twice', 'lost the thread', 'odd wording', 'repeats', 'could be plainer'] },
          tripped: { type: 'string', description: 'What tripped you, in a few words. No replacement wording.' },
        },
        required: ['quote', 'kind', 'tripped'],
      },
    },
  },
  required: ['read_smoothly', 'marks'],
}

// Keep in step with MARK_PROMPT in scripts/panel.py.
function markPrompt() {
  return `You are reading one document as one particular reader. This time the only question is how it reads, not whether you agree with it.

${seatBlock(A.seat || { who: 'a careful general reader' })}

Read the file at ${A.text_path} once, at that reader's pace. Read nothing else.

Mark every place where the reading did not go smoothly:
- a sentence you had to read twice ("read twice")
- a place where you lost the thread between one sentence or paragraph and the next ("lost the thread")
- wording that sounds odd, stiff, translated or machine-written, down to a single word: a linking word that says the wrong relation between two clauses, a set phrase that is not in its usual form, several words where one ordinary word would do ("odd wording")
- a word or phrase repeated until you noticed it ("repeats")
- a sentence that could say the same thing more plainly ("could be plainer")

Headings are part of the text: mark them in the same way.

For each mark give the exact words quoted from the text (a sentence or less), the label, and in a few words what tripped you. Up to fifteen marks, worst first. Your quotes are checked against the file by a script, and a quote that is not there is thrown out.

Do not propose new wording. Do not comment on the content, the claims or what is missing. Do not give a score. A long sentence that reads well is not a fault. If the page read smoothly, say so and return few marks.`
}

const EDIT_SCHEMA = {
  type: 'object',
  properties: {
    edits: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          quote: { type: 'string', description: 'The passage to replace: one or more whole sentences, copied character for character from the file, occurring only once in it.' },
          replacement: { type: 'string', description: 'The new wording for exactly that passage.' },
          reason: { type: 'string', description: 'What stumble this fixes, in one sentence.' },
          marks: { type: 'array', items: { type: 'string' }, description: 'Ids of the marks this edit answers, or an empty list for a style-rule fix.' },
        },
        required: ['quote', 'replacement', 'reason', 'marks'],
      },
    },
    left_alone: {
      type: 'array',
      items: {
        type: 'object',
        properties: { mark: { type: 'string' }, why: { type: 'string' } },
        required: ['mark', 'why'],
      },
    },
  },
  required: ['edits', 'left_alone'],
}

function editPrompt() {
  const rules = list(A.style_rules)
  const files = list(A.style_files)
  const marks = list(A.marks)
  const repeated = list(A.repeated_phrases)
  const long = list(A.long_sentences)
  const max = A.max_edits || 25
  return `You are the language editor for one document. What it says is settled: its claims, its order, its figures, its sources and its terms are not yours to change. Your job is how it reads.

The text is the file at ${A.text_path}. The document's panel file, with its purpose page, is at ${A.panel_path}; read it to know who the reader is.
${files.length ? `Read these style guides and follow them: ${files.join(', ')}.` : ''}
${rules.length ? `House style rules, which win over the style guides where they differ:\n${rules.map((r) => `- ${r}`).join('\n')}` : ''}
${A.spelling ? `The document is written in ${A.spelling === 'american' ? 'American' : 'British'} spelling; write your replacements in it. A name, a title and a quotation keep the spelling they have.` : ''}

${A.marks_path
    ? `Readers marked places where the reading stumbled. The marks are in the file at ${A.marks_path}: read it. Each entry under "marks" has an id, the sentence, what each reader said, and "marked_by", the readers who marked it; a sentence marked by more than one deserves most care. Ignore the "dropped" list.`
    : `Readers marked the sentences below as places where the reading stumbled. "marked_by" lists the readers; a sentence marked by more than one deserves most care.\n${marks.length ? JSON.stringify(marks, null, 1) : '(No marks were passed.)'}`}
${A.style_path ? `\nA script listed the phrases the text repeats and its longest sentences in the file at ${A.style_path}: read it. Repeating the name of a thing is correct; repeating a turn of phrase is worth a look. Check that each long sentence holds together; length alone is not a fault.` : ''}
${repeated.length ? `\nA script found these phrases repeated. Repeating the name of a thing is correct; repeating a turn of phrase is worth a look.\n${repeated.map((r) => `- ${r.times}x "${r.phrase}"`).join('\n')}` : ''}
${long.length ? `\nThe longest sentences, for you to check that each holds together. Length alone is not a fault.\n${long.map((l) => `- (${l.words} words) ${l.text}`).join('\n')}` : ''}

For each mark, decide whether a change of wording would fix it. If yes, propose one edit. If the mark is really about content, or the sentence is fine, leave it and say why in left_alone.

Rules for an edit:
- The meaning does not change. Every fact, figure, qualifier and citation in the passage survives, and nothing is added: no new claim, example, emphasis or hedge.
- Make the smallest change that fixes the stumble. Keep the writer's voice. Keep the names of things exactly as the text has them; a term does not get a synonym.
- Do not shorten a sentence only because it is long, and do not split a sentence that reads well.
- Do not add linking words to make the prose sound smoother. Fix the order of the ideas instead.
- "quote" is the exact passage you are replacing, whole sentences, copied from the file and occurring only once. Edits must not overlap.
- You may propose an edit no reader marked only where a listed style rule is plainly broken.
- At most ${max} edits. Fewer is better.

Every edit you propose is then tested blind: a fresh reader sees the paragraph with and without it, unlabelled, and an edit that does not win is thrown away. Propose only edits you expect that reader to prefer.`
}

// ------------------------------------------------------------------- run

// A seat's model is "claude" (the session's model) or a Claude tier pinned in the panel file.
const TIERS = ['fable', 'opus', 'sonnet', 'haiku']
const tierOf = (seat) => (TIERS.includes(seat.model) ? seat.model : undefined)

if (A.mode === 'compare') {
  if (!A.pairs_path && !list(A.pairs).length) return { mode: 'compare', verdicts: [], note: 'No pairs were passed.' }
  phase('Compare')
  const seat = A.seat || {}
  const out = await agent(comparePrompt(), { label: 'compare', phase: 'Compare', schema: COMPARE_SCHEMA, model: TIERS.includes(seat.model) ? seat.model : undefined, effort: seat.effort || 'high' })
  return { mode: 'compare', verdicts: out ? out.verdicts : null }
}

if (A.mode === 'mark') {
  if (!A.text_path) throw new Error('args.text_path is required')
  const markers = list(A.markers)
  if (!markers.length) return { mode: 'mark', markers: [], note: 'No Claude markers were passed.' }
  const marked = await parallel(markers.map((m) => () =>
    agent(markPrompt(), { label: `marker:${m.name}`, phase: 'Mark', schema: MARK_SCHEMA, model: tierOf(m), effort: m.effort || 'high' })
      .then((r) => ({ name: m.name, model: tierOf(m) || 'session model', result: r }))))
  return { mode: 'mark', markers: marked.map((r, i) => r || { name: markers[i].name, model: tierOf(markers[i]) || 'session model', result: null }) }
}

if (A.mode === 'edit') {
  if (!A.text_path) throw new Error('args.text_path is required')
  const editor = A.editor || {}
  phase('Edit')
  const out = await agent(editPrompt(), { label: 'language-editor', phase: 'Edit', schema: EDIT_SCHEMA, model: tierOf(editor), effort: editor.effort || 'high' })
  return { mode: 'edit', edits: out ? out.edits : null, left_alone: out ? out.left_alone : [] }
}

if (A.mode !== 'review') throw new Error('args.mode must be "review", "mark", "edit" or "compare"')
if (!A.text_path) throw new Error('args.text_path is required')
const seats = list(A.seats)
// Every seat may sit on another model, which the session runs through a delegator; the rule checker still runs here.
if (!seats.length) log('No seat runs on a Claude model: only the rule checker runs in this workflow.')
if (seats.length > 4) log(`Running ${seats.length} Claude readers; the panel is designed for four readers in all, two of them on Gemini.`)

const jobs = seats.map((seat) => () =>
  agent(readerPrompt(seat), { label: `reader:${seat.name}`, phase: 'Read', schema: READER_SCHEMA, model: tierOf(seat), effort: seat.effort || 'high' })
    .then((r) => ({ seat: seat.name, model: tierOf(seat) || 'session model', result: r })))
// Effort is pinned so a run does not depend on the effort the session happens to be set to.
jobs.push(() => agent(checkerPrompt(), { label: 'rule-checker', phase: 'Check', schema: CHECK_SCHEMA, effort: 'high' }))

const done = await parallel(jobs)
const readers = done.slice(0, seats.length).map((r, i) => r || { seat: seats[i].name, model: tierOf(seats[i]) || 'session model', result: null })
const checker = done[seats.length] || null
const failed = readers.filter((r) => !r.result).map((r) => r.seat)
if (failed.length) log(`No answer from: ${failed.join(', ')}`)
if (!checker) log('The rule checker returned nothing.')

return { mode: 'review', readers, checker }
