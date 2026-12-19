# Generation lock stalls

Before restarting a stalled service, capture the lock chain with
`lslocks -o PID,COMMAND,TYPE,MODE,BLOCKER,PATH`. Check the service journal for
`blocking_pids=` and `generation.lock reader held`. Each warning fires once
after 30 seconds. A writer waiting on generation-writer.lock may itself be
behind a writer waiting on generation.lock. Follow both links. PID information
is best effort from Linux /proc/locks and may be unknown.

Verify the holder's PID and process name, then run `py-spy dump --pid PID`
with the actual PID for each blocked Python process if available and permitted.
Record the timestamp and stacks privately before any restart. Omit locals
and redact sensitive paths before sharing. If attachment is unavailable,
preserve the reader stack from the journal. The warning does not revoke a
reader's access or interrupt a writer.
