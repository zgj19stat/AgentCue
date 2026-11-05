## Board interface

Use the dynamic tool shared_board with one argument named request, containing the JSON board request as a string. For example in functions.exec: text(await tools.shared_board({request: JSON.stringify({action:"overview"})})); No shell commands are available. The host binds worker, thread, arm and work-turn identity. Do not supply those identity fields yourself.
Each session permits 40 board actions including invalid actions, and 1200 seconds.
Failed requests still cost their actual board action. Ordinary rejections return failure_class="ordinary" and, where applicable, error_code/recovery with the exact input/chunk or next read to correct. They do not automatically execute that read, fix a payload or select work. Technical/protocol failures stop new dispatch.
Every response includes the remaining team session budget. No new slot available
means existing sessions may finish; do not assume another session will follow.
shared_context.session_action_budget also gives this session's maximum, used and
remaining actions. Keep actions for actual input reads and finish; a valid answer finish atomically submits the selected option.

On initial common exploration use overview. On later turns read the admitted ticket, and in history_summary read summary once before choices, then use relevant question_status/task_status/member_profile and actual inputs. A broad snapshot is optional. If the summary and current state identify a suitable candidate, proceed with targeted reads instead of browsing unrelated board history. In common_warmup and history_only, skip summary and fitted calculations. All 125 questions are open from the beginning. The initial
question page is rotated by worker ID, not assigned. Use questions with offset
and next_offset to browse all items; optional query/sub_domain/status filters.
Choose within the admitted batch or concrete continuation registered in this turn. Each question has its own source collection.
The common prompt jointly pursues all-question submission, distinct current-answer checks and resolution of concrete findings. The overview exposes these needs simultaneously. Workers choose their own scopes, functions, collaborators and tradeoffs; coverage has highest priority; no fixed roles or review quota applies. Artifact presence does not certify sufficient evidence.

Read actions:
- overview: compact ready-work counts/examples, active claims, unreviewed peer results and revisable working focuses. coverage_opportunities separately lists unsubmitted questions with and without published artifacts (counts and at most six rotated examples each), with recent artifact IDs/versions/types, published-synthesis counts and active-work/integration counts. Published results remain visible even after their task closes or is reviewed. This is included in the same overview action. Examples are factual leads, not judgments that an answer is ready or work assignments. Read question_status for complete exact versions and current claims; use targeted questions when the question text is needed.
- snapshot: optional question/project/offset.
- summary: one action returns the entire available 32-worker/four-function, two-dimensional representation: parameters {version,dimension,worker_ids,type_keys,alpha,beta,gamma,Z,W}, 140 numbers and 36 latent vectors, plus checkpoint/event cutoff, cumulative record interval, worker support and an own-session immutable local_cache token. No derived full matrix is sent. During common_warmup, do not call summary: this phase exposes no fitted parameters or token and summary queries are rejected. In history_summary joint-c64 is published before the branch starts; later complete estimates publish asynchronously while collaboration continues. A missing, corrupt or inconsistent published packet is a stop condition, not unavailable fallback. A newer checkpoint still being fitted is normal; the latest published complete packet remains available. No automatic parameter delivery occurs in other responses.
  Cache the complete packet in this session. Same-version repeat requests still cost one board action and return only a cache reminder; changing candidate, task or question revision never requires another statistical read. The first actual full read pins the latest published version for this whole session. Background publication can advance latest_summary_version; session_summary_version identifies your already read packet. CLAIM/COORDINATE accept that exact actually-read version, and local_compute reuses its immutable token. A new session must perform its own first full read even if private memory contains an old packet.
- question_status: question. Returns exact final, artifacts, reviews, active work, stage and revision; one state-read action, no statistical re-fetch.
  active_answer_integrations and first_answer_claim_possible_now report the current atomic conflict conditions, not evidence sufficiency. Overview ready-work examples also include claimable_now and blocking_answer_integration_ids, with blocked work still visible. These facts may change concurrently. Before proposing first_answer, use the latest returned question facts and request this status only when missing or potentially stale. A successful propose also returns an observed question_state; its revision can be used directly for an immediate CLAIM. Existing tasks use the latest observed question_status revision. A stale-revision rejection requires a targeted refresh. If integration is active, use complementary useful work or another current need instead of duplicate synthesis claims.
- task_status: task_id. Current task specification/state/owner; no statistics.
- member_profile: worker. Current member workload/history and focus; no fitted parameters.
- questions: optional offset/question/query/sub_domain/status; status is
  unsubmitted, awaiting_PASS or peer_PASS.
- sources: question, optional offset. Returns real chunk IDs.
- search: project="MultiDoc", question, pattern. Returns source excerpts.
- read_source: project="MultiDoc", question, chunks=[one to three real IDs].
- read_artifact: attempt_id. Read each actual input's exact version before use.

Phase gate: common_warmup and history_only have no fitted summary or cache token. The following fitted calculations apply only to history_summary (Base and Pro).
Pure local calculation (zero board actions):
Use the exact summary.local_cache object returned by your complete summary read:
{"cache":{"version":"the actual returned version","parameter_sha256":"the actual returned hash"},"comparisons":[{"kind":"B","worker":1,"function":"MultiDoc/extract"},{"kind":"A","worker":1,"peer":2}]}
Send the actual payload through the dynamic tool: `text(await tools.local_compute({request: JSON.stringify(payload)}));` Replace token placeholders with the exact returned values. No shell command is available.
The tool reads only the immutable parameter snapshot already obtained by this same bound call, then computes over it. You do not need to copy 140 numbers into each request. No caller-supplied path, other session, live board database/state, answer file, network, arbitrary code or board write is permitted. Alternatively, explicit summary.parameters plus comparisons may be supplied as numerical data; the trace checks the served version and hash. If local display or audit records are missing, continue your work in this original session; do not echo all parameters or repeat actions to supply audit evidence. Batch genuine comparisons (up to 4096 per request) and reuse the same token. Results give inner products and exp(beta_i+gamma_k+z_i dot w_k) or exp(alpha_i+alpha_j+z_i dot z_j), excluding self-cooperation. Numeric comparison/choice remains yours; the tool makes no work or role assignment. Pure calculations are recorded from the dynamic-tool trace, consume session time/model usage and create no participation/cooperation. History-only has the same tool declaration but no fitted packet or token; do not call fitted calculations or fabricate parameters.

Propose:
{"action":"propose","project":"MultiDoc","question":"exact ID",
 "expected_types":["extract","compare"],"description":"specific gap",
 "acceptance":"inspectable result","inputs":[],"parent":null,"tags":[],"purpose":"evidence",
 "target_attempt":null,"follow_up_reason":null}
purpose is evidence, first_answer, review or correction. Final-answer synthesis must use first_answer or correction. review is a focused task with review in expected_types and target_attempt set to its exact input artifact. correction requires follow_up_reason identifying the concrete issue.
Expected types describe intentions only. Use a separate work/task per question
when batching. Use existing work rather than reposting it as a new task.

Claim:
{"action":"claim","task_id":"T-...","reason":"why this work now",
 "partner":null,"question_revision":"from question_status","follow_up_reason":null,"summary_use":{"status":"unavailable","version":null,
 "alternatives":[],"interpretation":"concrete history or availability reason"}}
Submitted-question work is permitted before full coverage. A first check of the current answer needs no already-known error; other follow-up work needs a concrete follow_up_reason. Already-reviewed exact targets also need a new substantive reason. First-answer, version and duplicate-claim checks remain.
summary_use for an available model is, for example:
{"status":"used","version":"joint-c64","interpretation":"actual numerical basis and current work need"}
Allowed statuses are used, considered_not_used, single_option and unavailable. Available-model choices require one complete read of this version in this session and legal selected task/worker identities. The actual CLAIM/COORDINATE records the selected object; no previously returned candidate pair or competitor list is required. Optional alternatives/adopted values are descriptive. unavailable requires no fitted model and null version. Always read actual input artifacts/exact versions and needed source text before reuse; statistics do not replace evidence.

Prefer omitting alternatives and adopted values: the three-field status/version/interpretation object above is sufficient. If supplied, alternatives is a list of nonempty descriptive strings or objects {worker:1,function:"MultiDoc/extract"} / {worker:1,task_id:"actual T-..."}; structured identities are validated. Text is saved as an unverified declaration, not proof of a calculation or successful use. Put the actual comparison and reason in interpretation.

Finish:
{"action":"finish","attempt_id":"A-...","lease":"returned lease",
 "artifact":{"text":"actual result summary","inputs":[],"input_uses":{},
 "source_quotes":[{"project":"MultiDoc","chunk":"real chunk ID","quote":"literal text"}],
 "final_choice":null,"results":[{"id":"e1","kind":"evidence",
 "scope":"standalone","evidence_refs":["Q0"],"data":{"facts":["source-located fact"]}}]}}

There are four task types: extract, compare, inference, review.
results[].kind uses the six delivery structures below; scope is standalone or supporting.
Only standalone results add task types. All delivery data fields are required and must
be nonempty. evidence_refs may be empty only for review; artifact.inputs and input_uses are empty when no published input is used. Use explicit "not applicable" or uncertainty where appropriate;
do not fabricate findings to fill fields. Lists below contain strings unless
otherwise stated. evidence_refs lists Q0/Q1/... for source_quotes or actual input
A-... IDs. To ground an unsuccessful search, include artifact.search_records as
[{"question":"exact ID","pattern":"actual searched pattern"}] and cite S0/S1/...;
the board checks that you performed that search in this session. Describe the
search scope and uncertainty; no hit from one query is not proof of absence. Every non-review result needs evidence_refs. Each artifact input must
be used by a result or be its review target, and input_uses maps every input ID to
an explanation of its actual contribution. Supporting results do not add types.

- evidence -> extract: data.facts (list).
  source_quotes use short contiguous text from the exact cited chunk. Only whitespace and seven Latin PDF ligatures (ﬀ/ff, ﬁ/fi, ﬂ/fl, ﬃ/ffi, ﬄ/ffl, ﬅ/st, ﬆ/st) are equivalent. No punctuation, case, hyphen, wording, cross-chunk or fuzzy substitution is accepted. The rule is recorded in each published source_quote_checks. Quote failures identify quote_index/chunk; unread-source/input failures name the precise read needed. If a read peer artifact is the evidence, cite its A-... ID with input_uses rather than copying its original-source quotes without a source read in this call.
- comparison -> compare: data.objects (at least two distinct names), dimensions
  (list), findings (list).
- calculation -> inference: data.inputs (list), procedure (string), result
  (string), units (string), time_basis (string).
- inference -> inference: data.premises (list), reasoning (list), conclusion (string),
  conditions (string).
- synthesis -> inference: data.choice (A/B/C/D), input_uses (list of actual input
  IDs), rationale (string), remaining_uncertainty (string). Set artifact.final_choice
  to the same choice. Standalone only. Use at least one relevant other-worker
  artifact and explain its contribution; it cannot be a decorative citation.
- review -> review: data.target (input A-... ID), version (integer), checks (list),
  findings (string), verdict (PASS/FAIL/UNRESOLVED). Standalone only; target another worker's
  exact version. This automatically publishes the peer review and records its
  participation. There is no separate review action. Do not create a duplicate
  review summary task. Supporting recalculations do not add inference.

calculation, inference and synthesis are three delivery formats of the single inference
task type. A work containing both contributes only one inference participation.
Use inference in expected_types for any of these formats.

After publication, results are immutable. An identical finish retry is idempotent;
a changed retry is rejected. Reopen is for genuine new corrective work, not for
reposting a result. Publish actual partial findings and state remaining gaps;
completion or correctness is not needed for a useful participation record.
In artifact.text, make unfinished work easy to continue: identify what this result enables, the remaining answer-critical gap and next work with actual required input IDs. Do not create a redundant task or invitation just to record a handoff.

Other actions:
- focus: function (extract/compare/inference/review or null), reason. Revisable nonexclusive working focus; it creates no participation count.
- designate_final: question, attempt_id of a published synthesis; peer review is
  not required first. Only relevant other-worker inputs satisfy collaboration.
  A valid finish with final_choice and answer_assessment already submits the selected answer and returns designated=true. Do not duplicate that submission. This legacy action can designate an eligible peer synthesis after actually reading its exact version. A rejection is not submission; inspect the specific issue within the original budget.
- reopen: task_id, reason (specific supported correction).
- coordinate: structured self-continuation and addressed peer invitations, as specified below. Legacy invite is disabled.

Return final JSON with exactly summary (string), published_attempts (list of your own actual A-... IDs), useful_work_remaining (boolean), continuation_assessment (object described below), and continuity_proof (string). There is no top-level memory field. Put the concise work summary and private method note inside the summary string, as specified by the common policy. The continuity_proof contains the required private first-turn marker; never publish it to the board. The final response must satisfy the unchanged work_turn_response.schema.json.
Request construction: `const payload = {...}; text(await tools.shared_board({request: JSON.stringify(payload)}));`. For numerical comparison use `text(await tools.local_compute({request: JSON.stringify(payload)}));`. These are the only content tools; no shell commands or helper scripts are available. A malformed board request returns `failure_class:ordinary`, `error_code:INVALID_BOARD_REQUEST`, a raw-input SHA-256, recovery instruction and action-budget header; it consumes one action without publishing or executing the requested action. Correct the payload in the same session. After 40 actions, `BOARD_ACTION_LIMIT` rejects without further execution. A malformed local calculation returns `failure_class:ordinary`, `error_code:INVALID_LOCAL_REQUEST`, the raw-input SHA-256, zero board actions and a correction instruction before any cache read or arithmetic. Local cache/calculation errors and uncertain displays are warnings; correct them within this same session. Exclude the acting worker from A comparison peers; use B for worker/function comparisons. A rejected query in a condition without a summary exposes no parameters and permits continuing with state/history. Missing delivery records are warnings and do not require replay or extra evidence from the worker. Actual forbidden tool use, confirmed conflicting parameter versions/hashes, damaged execution provenance and a missing published summary remain integrity failures.


Shared numerical output: local_compute returns the unchanged fitted_mean_count plus activity_terms, activity_term, affinity_term/inner_product, and log_fitted_mean. activity_term + affinity_term = log_fitted_mean. A comparison_batch_sha256 identifies the parameter hash and requested comparison batch; repeated identical batches have the same hash. B accepts any documented worker ID, not only yourself. Optional summary_use.decision_basis can record needed_input_type, candidate_workers, calculation_batches and selected_input_versions already known at the choice. These declarations do not prove a comparison occurred or an artifact was used; actual tool records and accepted deliveries provide that evidence. No extra read or comparison is required to fill the record.


Shared coverage and review extension (Base, Pro and History):
- overview includes quality_status without an extra action. quality_status with optional nonnegative integer offset returns the same distinct-question counts and rotated pools (six examples each): unsubmitted, current_answer_unchecked, open_findings. Offset rotates each pool and makes older submitted answers accessible. No role, review quota or ranking of question difficulty is imposed.
- A first review of a currently designated answer does not need a previously known error. An additional review requires a substantive follow_up_reason. Claim conflicts, fresh question_revision, one active task per worker, summary and actual-input rules remain.
- Review data for a current answer must include answer_check:{question_scope:"...",decisive_evidence:"...",option_mapping:"...",strongest_alternative:"..."}. PASS/FAIL require a source_quotes entry from a source actually read in this call (for a source-first review, read_source after begin_review) and cited as Q0 (or its actual index) by the review result. UNRESOLVED records what cannot yet be checked and does not count as a completed current-answer check. Intermediate artifact reviews remain separate.
- Optional resolves_review_ids:["R-..."] and resolution_reason:"..." close explicit earlier FAIL/UNRESOLVED findings. The prior review work_id must be read and substantively used as an input in this call. Only a completed current-answer check can close them. Changing the final answer never silently closes findings or transfers old review coverage to the new answer. These are recorded, source-linked claims, not automated truth verification.
- Use separate work IDs for successive questions in one session. Each propose, state read, claim, source read and finish still consumes its normal action. There is no free batch publication, extra action budget or parallel claim by one worker. Reuse the full summary already read in this session.


## Coverage and source-first review (shared by Base, Pro and History)

All actions still consume one of the 40 board actions. Local fitted calculations remain summary-only. No new session or assigned role is created.

- `coverage_status`: optional nonnegative `offset`. Returns up to 12 unsubmitted question records, current artifact IDs, answer-candidate IDs and active work. Follow `next_offset` until null to inspect all pending questions. `coverage_priority` in every response gives required submissions per remaining effective session, observed rate, and a descriptive shortfall flag. Running/reserved sessions are included in remaining and may already have used actions.
- `quality_status`: includes `pass_challenge_candidates`, including early PASS answers, with exact final IDs, prior reviewer IDs and active review counts. No benchmark answer is used to construct this pool. A candidate need not be wrong and is not assigned to a worker.
- For `claim` of work on a submitted question when coverage is incomplete, add nonempty `budget_tradeoff`. State the concrete expected benefit versus advancing an uncovered question. The field records reasoning, not approval of semantic merit.
- `begin_review`: `{action:"begin_review", question:"...", reason:"Fresh derivation of an untested option constraint", budget_tradeoff:"Why this check is valuable despite remaining unanswered questions", summary_use:{...}}`. Atomically proposes and claims current-answer review using existing conflict, summary and version rules. Returns attempt_id, lease, task_id, target_attempt, target_version, question_material and prior-context status. A worker cannot review their own answer. No current answer text or peer rationale is returned. Same-call prior artifact/context exposure to this question is rejected. Older exposure remains disclosed rather than erased.
- `commit_review_judgment`: `{action:"commit_review_judgment", attempt_id:"...", judgment:{choice:"A", question_scope:"...", reasoning:"...", option_mapping:"...", strongest_alternative:"...", uncertainty:"...", prior_exposure:"none_known", source_quotes:[{project:"MultiDoc",chunk:"...",quote:"..."}]}}`. Use `UNRESOLVED` if insufficient evidence and `known_prior` or `uncertain` for prior exposure. A definite option requires literal source quotes and a read_source of each cited chunk after begin_review; search alone is only a locator. The judgment is immutable; returns sha256 and the exact target to read. Not a final designation or review delivery.
- Then `read_artifact` of target, source checks as needed, and normal `finish`. Review result.data must also contain `precommit_sha256` and nonempty `comparison_to_precommit`. Existing target/version, input-use, source-quote, four-criterion and finding-resolution validation still applies.
- `abandon_review`: `{action:"abandon_review",attempt_id:"...",reason:"..."}`. Releases your active source-first review without a completed check. No new budget.

While awaiting precommit, only the selected question's original-source reads, commitment, abandonment or explicit decline_ticket are permitted. Declining interrupts unfinished claims for that invitation and releases its responsibilities; it does not reveal answer contents. Broad board reads and other writes are rejected. Metadata previews no longer expose artifact text in overview/snapshot, and question_status hides final choices. Snapshot/task descriptions can still contain answer-bearing context: avoid them before choosing a source-first check; any such prior exposure is conservatively recorded. Private memory or inference from other context is not certified blind. Only the returned board protocol is permitted; bypassing it is outside the experiment contract.

A second source-first review of a PASS needs a substantive reason, not proof of an error. All workers may perform any function and sequentially handle several questions. Successful process completion and 125-question coverage are reported separately.

## 40-action work cycle (identical for Base, Pro and History)

The total limit is 40 actions, including state reads, source/artifact reads, writes and rejected requests. It is not a separate history-query quota. Each response still returns coverage_priority and session_action_budget without an additional action. Reuse these totals rather than request duplicate status reads. Exact source and artifact evidence requirements remain unchanged; in SOURCE_ONLY, source citations still require read_source after begin_review.

A successful propose returns {task_id, question_state, state_reuse}. question_state has the same observed, answer-choice-masked state as question_status, including revision. This is one charged request with a recorded question-state view, not two charged actions. Pass that revision when claiming immediately; concurrent changes may cause STALE_QUESTION_REVISION and active integration conflicts are still checked. No peer rationale, source content or statistical summary is added. Propose remains blocked during SOURCE_ONLY.

After successful finish, designate_final or abandon_review, shared_context.continuation_check reports remaining_actions, worker_has_active_work, coverage_complete and a decision reminder. It supplies no suggested task or peer answer. For an answer, check the designated=true confirmation already returned by finish before moving on. Use the information already returned to decide whether another substantive work fits the remaining actions and time. Read further only for a concrete information need. Continue autonomously when feasible; otherwise record the limiting reason. There is no automatic extra model turn or extra session.

The final response must include continuation_assessment with stop_reason (action_budget, time_budget, available_work_blocked, no_supported_useful_work, yield_to_team, or unrecoverable_tool_failure), remaining_actions, unsubmitted_questions, next_opportunity_or_blocker, and reason. Counts are the last observed values, or null if no usable response was received. This is worker self-report; use the actual call ledger and tool records to verify it. useful_work_remaining describes team needs and may be true when this worker must stop.

`demand_status`: no additional fields. Returns answer-free coverage counts, historical/recent/active worker counts per function, and independent unchecked-final opportunities for this worker. Costs one board action. Same in all arms. This packet is also in overview and the host turn message. Counts do not assign roles or certify capacity.

Review participation and exposure are separate: nonparticipant_review_candidates exclude recorded solution producers/comparers/correctors, not mere readers. commit_review_judgment may include solution_participation=none|participated|uncertain. reviewer_relation records this distinction; review_mode retains the prior exposure classification. Viewing an answer is permitted before begin_review and must be disclosed as known_prior when recorded. Once begin_review starts, the source-only/precommit/target-comparison sequence still applies.

## Concrete coordination interface
Legacy invite is disabled in this candidate. Use coordinate (one charged board action):
{"action":"coordinate","continuation":null,"invitations":[{"recipient":7,"spec":{"entries":[{"kind":"task","question":"exact Q ID","task_id":"existing T ID","function":"compare","inputs":[{"id":"exact A ID","version":1}]}],"reason":"specific missing contribution","partner_basis":"actual relevant experience and availability","expected_output":"inspectable aligned evidence","singleton_exception":null,"summary_use":{"status":"unavailable","version":null,"interpretation":"actual history basis"}}}]}
continuation requires a recorded task attempt, delivery or source/artifact investigation in the current turn; overview/summary/ticket-only scanning is insufficient. It may be a spec of the same form, addressed to yourself; invitations may address other workers or use recipient=null for open work. Every spec has exactly these six fields. A task entry must match the existing task's question, main function (the first expected_types entry) and complete input ID/version list. Use propose first if a genuinely needed task does not exist. Each spec contains 1–3 distinct questions and one function. Use your current read summary version/status in Base/Pro; unavailable/null in common/History. reason, partner_basis and expected_output must be concrete nonempty strings. The host checks structure, not their semantic truth.
A review entry is {"kind":"review","question":"Q","function":"review","target_attempt":"A","target_version":1,"challenge":null}. A checked version needs a specific new challenge string. Routine review batches need 2–3 entries; for a singleton supply singleton_exception={"kind":"urgent"|"tail"|"other_work_blocked","reason":"specific explanation"}. tail requires full submission. The other exceptions are recorded judgments, not certified urgency.
coordinate returns continuation ticket ID or null and invitation IDs. It atomically replaces your pending continuation; it does not cancel invitations already sent to others. To sleep use continuation=null. Omitted coordination defaults to sleep. A final yield/blocked/no_supported_useful_work or useful_work_remaining=false cancels your pending self-continuation, but retains valid peer invitations.
finish may include an optional coordination object with the same continuation/invitations fields; publication and coordination commit together. Duplicate identical finish+coordination returns the stored receipt; changing already-published coordination through finish is rejected. Use a new coordinate request to replan.
read_ticket: ticket_id. A recipient may read its assignment; any running worker may read a committed pending offer. It is one charged action. The startup header contains only ticket ID/reason, not free input contents. Read the original artifact versions before using them, even if the ticket names them. Ticket presence is not a source read or review judgment.
decline_ticket: ticket_id, reason. Only the recipient can reject its pending ticket or current active assignment. This records an unsuccessful activation, not a delivery. The same recipient/scope/input version request cannot be repeated after rejection or a no-delivery outcome without a changed canonical scope or exact input version. Merely renaming a task does not constitute change. Do not evade this with duplicate task proposals.
Waiting offers are nonexclusive. Responsibility starts only at the atomic dispatch reservation, immediately before native work startup, and is rechecked before turn/start. RESERVED/ACTIVE scope uses (question, main function), or exact final attempt/version for review. Aliases cannot bypass a reserved scope. Pending offers deduplicate identical demand but do not block another active worker from claiming it. A stale offer is cancelled before startup without a work turn. Validity is checked again after reservation. Completion, refusal, failure/closure or input invalidation releases responsibility. A routine review batch shrinking to one cancels without waking unless its recorded singleton exception applies.

For this candidate, overview/demand_status metadata includes all workers' running-turn status and pending-ticket counts, plus your own ticket IDs, committed open-offer metadata and held_responsibilities (ticket ID, recipient, state, question/function and exact review version). question_status also returns the relevant holds, and overview does not mark a scope held for someone else as claimable. These fields contain no artifact text or invitation reasoning. This is availability metadata, not a competence ranking or an admission grant. Read an addressed ticket for its contents. Do not start a new turn to poll these fields.

OPEN WORK AND DISPATCH RESERVATION (supersedes invitation-time holding)
coordinate keeps the same {continuation,invitations} keys. Each invitations element is {recipient: integer worker ID or null, spec: TicketSpec}; null publishes an open offer. Maximum three offers; exact scope/input and summary_use schemas remain unchanged. A named offer is nonexclusive while PENDING. RESERVED/ACTIVE responsibility begins only when the host reserves the concrete scope before dispatch. Other running workers may claim an unreserved committed offer. Open work matches one eligible available worker by fewest recorded starts, then ID; it does not broadcast. No automatic tasks, timer wake, summary wake or coordination-only turn. register optional self-continuation and peer/open offers in one coordinate call to permit cross-question parallel work.

BUDGETED DEPTH v1: read_ticket may return an open ticket with issuer=null. It was generated from a finite public-evidence inventory after a real committed call. Its reason specifies the concrete source range or inferential/comparison facet, and its entries pin input versions. This is not a peer request and does not certify usefulness. Follow the same claim, exact-input-read, finish and decline interfaces. Two distinct nonparticipant checks of a current final are eligible before an ordinary review offer becomes already_reviewed.

ANSWER CLOSURE EXTENSION: propose accepts optional resolution_check as specified in the shared policy. finish accepts artifact.answer_assessment for every final_choice and artifact.resolution for non-answer inference. question_status returns resolution_state. Successful finish atomically designates a valid worker-selected synthesis. It does not infer an answer or change grading.
