# How a job runs

From submission to outputs, notifications and recovery.


## How a job runs

1. The UI or API submits a job (`POST /api/jobs`). The job records the active
   local engine (`comfyui` or `stable_diffusion_cpp`); a job run on a remote
   backend is ComfyUI and has mode `paid`.
2. The profile, presets, LoRA selection and input are validated against the
   selected engine and its model evidence, then stored in SQLite. LoRA selection
   is recorded on the job. A profile without a `stable_diffusion_cpp.json`
   sidecar (other than `remove_bg`) and Paid/remote jobs are rejected on
   stable-diffusion.cpp.
3. A single in-process worker takes the job and dispatches by engine:
   - **ComfyUI** renders the profile's graph, submits it to the chosen local or
     Paid backend, streams progress over its websocket, and records the backend
     mode.
   - **stable-diffusion.cpp** is local-only. The worker builds the native
     `/sdcpp/v1/img_gen` or `vid_gen` request from the profile sidecar, submits
     it to the loopback server, polls job status/progress (with cancellation),
     and decodes base64 media results. `remove_bg` still runs its
     engine-independent utility path.
4. Progress is forwarded to the UI as SSE. Cancellation maps to the engine's
   own cancel endpoint and is confirmed only from a terminal job status; failed
   native jobs that never reached a terminal status use the same cancel path.
   Every native request has a finite default timeout, and an unknown submit
   outcome keeps the queue blocked while Kiyora stops an owned server or waits
   for the operator to confirm **Free the queue** (the server may still be
   rendering). The queue stays held while native recovery is unconfirmed, unless
   the job is gone (404/410), an owned server process exited, or the operator
   explicitly frees it. Restart recovery marks in-flight jobs `interrupted` and
   stops owned unconfirmed native servers.
5. Outputs are copied to `data/outputs/<job_id>/`, thumbnails are generated, and
   metrics record `engine`, engine job id, kind, actual native model
   (`engine_model`) and server timing where available.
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

Re-run reproduces the same profile, params, seed and recorded LoRAs on the
current local engine, subject to that engine's profile support. A saved
checkpoint from the other local engine is translated to the active engine's
default; an unrecognised checkpoint is rejected. Add text to
**Revise** to queue a new job with an additional direction. Before a
stable-diffusion.cpp job starts, ComfyUI's resident weights are freed
best-effort. stable-diffusion.cpp has no free endpoint, so owned servers rely on
a configured weight-residency TTL or a managed restart.
