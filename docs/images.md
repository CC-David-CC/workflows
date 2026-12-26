# Review images on PCC

For one set of screenshots, load the files once and branch from the shared context. Only a local caller can select files. The MCP tools accept text, names and quotes. The client uploads bytes into the pinned PCC namespace and verifies the returned content identities.

```bash
workflows qcodex --context "Review the changed mounting holes." \
  --image before.png --image after.png -- --app solid
```

Ask Qcodex to inspect `pcc_graph` and fork two reviews from `base`. You can also attach a new image to just one branch.

```bash
workflows fork --state "$state" --from diagnosis --image detail.png closeup "Review this detail."
```

## More than eight images

BranchWrite and the native PCC mixed-input path accept up to eight new images per request. Each file must be a still PNG or JPEG up to 16 MiB and 16 million pixels. For larger sets, use ordered filenames and a gallery. The default creates independent groups sharing a common prefix. Each group generates a bounded answer and can have its own follow-up.

```bash
state=$(mktemp -d)
workflows gallery --state "$state" --branches 32 --tokens 24576 \
  --context "Check the assembly against the drawing." \
  --question "Report each image number and any visible interference." views/*.png
workflows graph --state "$state"
workflows fork --state "$state" --from images-3 --evidence images-7 comparison "Compare findings."
```

For a continuous sequence, add `--chain` when creating the gallery. Each group then starts from the previous group's completed snapshot. Earlier checkpoints remain available. A chained gallery stops on an incomplete answer. Keep the originals in the same order for an identical rerun. The default group size is eight. Reduce `--batch-size` if a small context cannot hold the next group. Each run allows up to 64 forks, so 512 images in 64 independent groups use every slot. Reserve slots for later reviews.

This batching applies to native PCC workflows. The normal Qcodex attachment path still has its own provider limits. A NemoChonk eight-image error describes the accepted request size on that route. It tells us little about the context capacity or Qwen4 encoder.

## Qwen4 configuration

The [PCC change](https://github.com/CC-David-CC/Private_Context_COW/tree/qwen4/4k-image-default) is based on [research/nano-roofline at a35a04d](https://github.com/CC-David-CC/Private_Context_COW/commit/a35a04dabfbd6a68b4a8d1d5cc5eab977bf71b7e). New Qwen4 mixed profiles default to at most **4,096 visual tokens per image**. Explicit smaller settings remain effective. Existing workers require a rebuild, a fresh matching profile and a refreshed BranchWrite connection. See [PCC upgrade instructions](https://github.com/CC-David-CC/Private_Context_COW/blob/0c87f776177348345c08faff9c840d56bd05702c/docs/PCC-INTERFACE-CHANGELOG.md#qwen4-per-image-token-budget). Other model families retain their own geometry.

The [Qwen4 checkpoint geometry](https://github.com/CC-David-CC/Private_Context_COW/blob/0c87f776177348345c08faff9c840d56bd05702c/tools/qwen4_checkpoint.py) has 16-pixel patches and a two-by-two spatial merge. One visual token represents roughly 32 × 32 pixels after preprocessing. A 4,096-token square grid is about 2,048 × 2,048 pixels. The actual grid depends on dimensions and rounding. A 3,840 × 2,160 screenshot may still be resized. Use a close-up for fine print.

| Average visual tokens per image | Images in 400,000 tokens, ignoring all overhead |
| ---: | ---: |
| 512 | 781 |
| 1,024 | 390 |
| 2,048 | 195 |
| 4,096 | 97 |

Reserve room for instructions, image markers, observations and output. The effective capacity is the configured worker's available window. Independent groups each have their own window. For an image suffix, Workflows checks room for the text, generation and a full 4,096-row grid plus two markers per new image. PCC validates the actual encoded input. A full image at width 2,048 uses about 32 MiB of FP32 embedding data before other state.

The 200-image CPU test uses small synthetic images and deterministic inference. It checks batching, branch reuse and the absence of extra encoder calls. It does not measure GPU memory, image quality or real-model throughput.
