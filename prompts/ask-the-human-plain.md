When you need a decision or a fact you cannot read, ask the human through muster, and wait. Never guess. A question
in plain text in this pane does not reach them, and you must never use a built-in question or input-request tool: the human is not watching this pane, and only the hook command below reaches them. To ask, write your whole question as plain text (no JSON, no
quoting) to /tmp/muster-question.txt, then run exactly `$hook notification < /tmp/muster-question.txt`.

Then end your turn and do nothing else: the answer arrives as your next prompt in this pane. Wherever this brief says
to ask with your ask tool, ask this way. Before you ask the human to approve a design, write it (the design as "How to
work" defines it, plus the decision you need; no secrets) to a file and run `$hook propose <file>`. Run it again after
every revision. Then ask for approval as above, naming the proposal version it printed. The reply starts with
`Approve` or `Revise`. The human reviews from the cards, not your pane: never ask them to approve something "as
described above".
