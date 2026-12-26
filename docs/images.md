# Review images on PCC

Qwen4 and NemoChonk accept ordered PNG and JPEG images. A request can contain hundreds of small images if it fits the model and upload budgets. There is **no fixed image count** in image policy v1.

## Check the selected service

Run `workflows check-models` to read the Qcodex catalog without starting inference. In Qcodex use `/workers` for the advertised per-image and request limits. The command `workflows doctor` reads the selected Qcodex worker's effective policy. Both checks use the same login as ordinary chat.

[PCC defines the defaults](https://github.com/CC-David-CC/Private_Context_COW/blob/cb9ab527c77c1c3c6573d606e6cce05dcd8f8267/experimental/branching_context/src/context_time_travel/vision_policy.py). A worker can have a smaller encoder or context. A gateway can enforce a smaller transport or memory budget. Clients read the effective limits and the serving stack makes the final admission decision.

| Resource | Default ceiling |
| --- | ---: |
| Visual tokens per image | 4,096 |
| File bytes per image | 16 MiB |
| Source pixels per image | 16 million |
| Source pixels across the request | 128 million |
| Decoded memory across the request | 512 MiB |
| WebOS JSON body, including base64 and conversation history | 128 MiB |

Each placement counts even for repeated bytes. The memory check charges four bytes per pixel after rounding both dimensions up to multiples of 32. The gallery preflight includes the image data's base64 cost. Allow headroom for the rest of the serialized request. The gateway enforces the complete body size.

## How many images fit?

In 400,000 tokens, 97 images at 4,096 visual tokens each would use 397,312 tokens. At 1,024 tokens each the theoretical count is 390. These calculations ignore text, separators, tool history, output and every byte and pixel check. For example, only 30 unscaled 2,048 × 2,048 screenshots fit the default 128 million source pixels, even if the context could fit more. Reserve space for the answer.

The [Qwen4 grid](https://github.com/CC-David-CC/Private_Context_COW/blob/cb9ab527c77c1c3c6573d606e6cce05dcd8f8267/tools/qwen4_checkpoint.py) uses roughly one visual token per 32 × 32 pixels after processing. A 64 × 64 grid uses 4,096 tokens. A 4K screenshot may still be resized. Send a crop for fine print. [NemoChonk](https://github.com/CC-David-CC/Private_Context_COW/blob/cb9ab527c77c1c3c6573d606e6cce05dcd8f8267/native/nemochonk/README.md) uses its own grid of up to 55 × 55 visual positions plus separators. The shared ceiling leaves both tokenizers free to use fewer tokens.

In a live check, both routes accepted 257 placements of a repeated 28 × 28 thumbnail. The images used 257 visual tokens on NemoChonk and 2,313 on Qwen4. Both rejected a 4,001 × 4,000 source image. A NemoChonk child with the identical prompt reused all 534 input tokens. Changing the pixels forced a fresh prefill. These measurements apply to the tested inputs.

## Attach images to a graph

Workflows stages host-selected files for Qcodex as ordered local images and records the SHA-256 digest of each input. Only the local caller can select files. The MCP tools accept text, names and quotes. Graph children inherit the parent conversation including earlier images. Qcodex and the serving stack can resize the inputs.

Both live Qcodex workers accepted 257 thumbnail placements in a single gallery turn during the integration check. This checked admission and settled usage. Image understanding requires a separate task with known answers.

```bash
state=$(mktemp -d)
workflows qcodex --state "$state" --context "Review the changed mounting holes." \
  --image before.png --image after.png -- --app solid
workflows fork --state "$state" --from base --image detail.png closeup "Review this detail."
```

## Review a gallery

The gallery checks all files and groups them by the advertised byte, pixel and memory budgets. Each group can contain more than eight images. The default creates independent siblings with a shared prefix. PCC determines the actual encoded length. Use `--batch-size` to set a smaller maximum for a particular review if context is tight.

```bash
state=$(mktemp -d)
workflows gallery --state "$state" --branches 32 --tokens 24576 \
  --context "Check the assembly against the drawing." \
  --question "Report each image number and any visible interference." views/*.png
workflows graph --state "$state"
```

Use `--chain` for a continuous sequence. Each group starts at the previous completed turn, so earlier images consume context. A chained gallery stops on an incomplete answer. Earlier checkpoints remain available. Keep the files, order and group boundaries the same when resuming. Reserve some of the run's fork and output allowance for later questions.

## Swap a worker

1. Deploy the same [PCC policy revision](https://github.com/CC-David-CC/Private_Context_COW/tree/qwen4/4k-image-default) to the gateway and workers. Rebuild the native reader and refresh the encoder profile and catalog as described in the [upgrade instructions](https://github.com/CC-David-CC/Private_Context_COW/blob/cb9ab527c77c1c3c6573d606e6cce05dcd8f8267/docs/PCC-INTERFACE-CHANGELOG.md#image-admission-policy-v1). Existing profiles can retain a lower limit.
2. Capture the model catalog and a separate JSON report from the replacement worker. A report can contain `image_policy` at the top level or under `limits`, as in the PCC capabilities response. For an external encoder check its running token ceiling as well.
3. Compare the two before routing traffic. Repeat `--worker-report` for each worker. Omit `--catalog` to read the current Qcodex catalog.

```bash
qcodex models --json > catalog.json
workflows check-models --catalog catalog.json --worker-report "$MODEL_ID" worker.json
```

The command rejects missing or inconsistent policies on advertised vision routes outside maintenance. It compares supplied reports against the catalog, allowing tighter gateway byte, pixel and memory limits. Only entries marked `report_checked` had an independent report. A listing or saved report cannot prove availability. Check health and run a controlled image and fork request before restoring traffic.
