# How a job runs

From submission to outputs, notifications and recovery.


## How a job runs

1. The UI or API submits a job (`POST /api/jobs`).
2. The profile, presets, LoRA selection and input are validated and stored in
   SQLite. LoRA selection is recorded on the job.
3. A single in-process worker takes the job, renders the profile's ComfyUI graph
   and submits it to the chosen backend.
4. ComfyUI progress is streamed back over its websocket and forwarded to the UI
   as SSE.
5. Outputs are copied to `data/outputs/<job_id>/`, thumbnails are generated, and
   metrics are recorded.
6. Discord/Telegram notifications and an optional signed webhook are delivered.
7. Failures write an error artifact under the resolved state log directory and
   never stop the queue. On restart, interrupted jobs are marked failed rather than left hanging.
8. Queued jobs can be removed before they start, running jobs can be stopped
   (Kiyora removes a pending prompt or interrupts its owned running prompt in
   ComfyUI, then confirms it left the queue; targeted interruption requires
   ComfyUI 0.3.57 or newer, and older versions skip the interrupt rather than
   stopping unrelated work), and finished jobs can be deleted together with
   their output directory. Held Batch Edit takes do not count in queue
   positions or agent queue limits.
9. **Submit** in the **Revise** section copies the current output into a new input upload
   (Ref 1), appends any extra references, and queues an edit job with the chosen
   profile (`flux3_edit` for images and `vace_edit_paid` for Paid clips). The new job records
   the original as its parent.

Re-run reproduces the same profile, params, seed and recorded LoRAs. Add text to
**Revise** to queue a new job with an additional direction.
