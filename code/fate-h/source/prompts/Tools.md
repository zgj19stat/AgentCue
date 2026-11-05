TOOL ENVELOPE
Every tool receives {"request":"<JSON object as a string>"}. Host-supplied identity binds the thread, session and worker. Never invent tool results or receipt IDs. Each action has typed fields; a work/check/evidence ID is a string, not an object. Unknown action fields are rejected. Invalid calls consume one tool action and must be explicitly corrected within the same session; the host never substitutes an ID or automatically retries.

shared_board actions:
- gather_context: current inventory, task IDs, solved tasks, worker availability, admitted ticket, team session budget and summary availability metadata. Parameters are returned only by read_core.
- read_core: Base/Pro must call this once before any new work/partner choice in every session. The first response contains all parameters and a hash, pinned for the whole session. Repeats return only a cached-read acknowledgement and still spend an action. Common/History receive available=false.
- read_task {task}: original statement, tags and source_receipt.
- list_work {task?,before_rowid?}; list_deliveries {task?,worker?,before_rowid?}.
- read_ticket {ticket_id}: only your currently admitted ticket.
- decline_ticket {ticket_id,reason}: explicitly decline your admitted ticket.
- propose {task,description,acceptance,scope_key,main_function,expected_output,interfaces,inputs,review_target?,parent_work?,offer?,recipient?,basis?,novelty?}. main_function is retrieve|derive|integrate|verify and names the intended reusable output. verify with independent review requires an exact review_target; verify repair instead needs exact input references; its target need not be read before proposal or claim. inputs=[{id,version}], an exact output scope; leave review inputs empty until after theorem-first precommit, then read and cite the review target in the publication. Optional basis is a list of published delivery IDs, novelty is explanatory text, and recipient is an integer worker ID or null. Optional offer is {recipient,reason,partner_basis,summary_use}, with recipient:null for open work or an integer worker ID for an invitation; otherwise use coordinate.
- claim {work_id,reason}: returns lease. Only one active owned contribution per worker. After publishing or explicitly declining the admitted work, another concrete eligible unreserved scope can be claimed in the same session. Explain a main-function change in reason; preserve useful functional continuity across compatible tasks.
- release_claim {work_id,lease,reason}.
- reopen {work_id,reason,new_evidence}: reopen a blocked scope only when there is new evidence; it does not automatically wake a worker.
- supersede_work {work_id,replacement_work,reason}: both work_id and replacement_work are existing work ID strings. First create a distinct replacement scope with propose, retain its returned work_id, then pass that string as replacement_work. Example: {"action":"supersede_work","work_id":"W-old","replacement_work":"W-returned-by-propose","reason":"The new scope includes the newly published input"}. A work description object is not accepted. The two scopes must concern the same theorem; the obsolete scope must be yours and open/blocked.
- read_delivery {id}: exact version and results, with immutable Pro review plan when applicable.
- read_check {check_id}: exact checked candidate and receipt. Read the publishing delivery first, then use an exact L-* from its payload.attached_checks (or its explicit data.check_id). Publishing results[].evidence with your own E-* Lean receipts attaches those checks, including multiple checks without a single data.check_id. Mentioning L-* only in prose does not publish a private check.
- review_precommit {work_id,lease,theorem_contract,check_plan,source_evidence}; Pro also supplies confidence, scope_constraints, verification_questions, source_receipts.
- read_review_precommit {work_id,lease}; read_pro_review {work_id,lease} (Pro).
- record_review_checks {work_id,lease,plan_sha256,checks:[{issue_id,status,tested_predicate,check_performed,finding,evidence_ids}]} (Pro).
- publish {work_id,lease,results,inputs,submit_proof?}. Publication inputs are [{id,version,use}]. Every exact input ID is also a separate result evidence item. Results are {type,standalone:true,evidence:[E_evidence_id_or_exact_D_input_id],data:{...}}.
  check_lean returns two distinct strings: check_id=L-* identifies the checked Lean artifact; evidence_id=E-* is the receipt cited in results[].evidence. Put L-* only in data.check_id, submit_proof.check_id or read_check.check_id. E-* is not accepted in a check_id field. A peer D-* delivery is an exact input: read it and cite {id,version,use}.
  Result data may retain additional explanatory JSON annotations; these do not certify a proof or replace required fields.
  retrieve data: declarations (nonempty list), applicability.
  derive data: claim (a precise local interface), proof_plan, remaining_goals (list, possibly empty), check_id optional in lemma or target mode.
  integrate data: claim, proof_plan, remaining_goals, check_id required in lemma or target mode; the check may fail mathematically but must have executed. Explain already callable input versions and the original-target or concrete major-branch closure endpoint. An unproved local proposition is derive; routine reuse/adaptation is retrieve. Local components do not solve the original target.
  repair data: target, diagnosis, change, check_id optional.
  review data: target (delivery ID), version, checks (nonempty list), findings, verdict. Pro also confidence_check_sha256.
  submit_proof is exactly {check_id}. It is allowed for target-mode checks only.
- coordinate {continuation:<spec or null>,invitations:[{recipient:<worker ID or null>,spec:<spec>}]}.
  Each spec: work_id, inputs:[{id,version}], reason, partner_basis, expected_output,
  summary_use:{status:used|considered_not_used|single_option|unavailable,version,reason}.
  A continuation names existing concrete work. Offers are eligible only after the issuing session commits.
- board_read {task?}; board_grep {query,task?,after_id?}; board_unfold {id}.
- board_write {task,kind:OBSERVED|FACT|FAIL|CLAIM|PROOF_SUMMARY,text,detail?}; message {recipient?,text}.

search_mathlib:
{task,query}. Returns top-10 declarations from the frozen Mathlib index and an evidence_id. An exact qualified declaration name, such as Nat.add_comm, is returned first; other results use BM25 over names and types. It performs no network search.

check_lean:
{task,work_id,lease,candidate:{proof:"by ...",helpers:[{name:"aux_name",type:"∀ ...",proof:"by ..."}],mode:"target"}}
For a closed intermediate lemma set candidate.mode:"lemma" and candidate.lemma_type:"∀ ...". No replacement formal_statement is accepted. No free-text command, custom imports, standalone axioms, native_decide or meta-programming commands are accepted by this initial checker. A compile failure returns diagnostics. A complete valid target still needs explicit publication/submission to count.

local_compute:
{comparisons:[{kind:"A",worker:1,peer:2},{kind:"B",worker:1,function:"verify"}]}.
Returns full fitted cumulative means with activity/affinity decomposition from the pinned summary. Unavailable in common and History. It never changes counts.

Automatic context is bounded to 32 news entries and 16 visible work scopes. This is a metadata window, not deletion of earlier records. Use gather_context, paginated list_work/list_deliveries, board_read or board_grep when the current contribution needs more history. The team session_budget field reports the stage target, completed sessions, occupied reservations and remaining capacity. It is a host snapshot; concurrent work can change it.

Publication may include main_function and function_change_reason if the actual reusable output differs from the proposed function. The main function must be present among its standalone results. gather_context includes functional_work: currently claimable counts/examples by function (using the actual claim guard; these may be zero while you hold an active scope), exact-version independent review candidates, available colleagues and your actual recent choices. This metadata does not expose target content or certify ability.

The four main_function/summary keys are retrieve, derive, integrate, verify. Publication result types are retrieve, derive, integrate, repair, review; repair and review both map to verify, once per work. A main_function=verify work may publish either subtype; independent review still requires review_target, source-first precommit, an eligible nonparticipant, and all Pro checks when applicable. An integrate result must attach its actually executed lemma- or target-mode check. Any substantive retrieve/derive/integrate/repair result may submit its exact checked original target. Classify by the gap removed: existing-result reuse and standard adaptation is retrieve; construction and proof of a missing local proposition, including Lean implementation of a verbal proof, is derive; assembly of ready callable components into the target or a concrete major branch/interface is integrate; exact-version independent review or bounded correction of a public defect is verify. Integrate proposals need exact ready published inputs; a text proof plan alone is not ready.
