# hardware-inference

An open-source transformer inference chip written in SystemVerilog, targeting the Xilinx ZCU104.

The whole model runs in hardware. There's no CPU or instruction stream deciding what happens next, the order of operations is built into the circuit. The host sends a token in and gets the next token back.

How a token goes through it:

1. The token looks up its embedding vector from memory.
2. A sequencer walks that vector through every layer of the model.
3. In each layer, a systolic array does the weight multiplies, an attention unit compares the token against earlier ones saved in a KV cache, and a vector unit does the small math (normalization, softmax, activations).
4. After the last layer, the chip scores every possible next token and picks the highest.
5. That token gets fed back in and it repeats.

The point of the project is batching. With one request at a time, the chip spends most of its time waiting on memory for weights. With many requests at once, every weight read does work for all of them.

Every block is checked bit for bit against a Python model of the same integer math.

## Status

The matmul engine is done, write-up in [docs/matmul.md](docs/matmul.md) (tagged `matmul-v1.0`). Everything else is in progress.

## Roadmap

- [x] Systolic matmul engine, three architectures compared through synthesis and implementation
- [ ] stories260K (a 260K parameter Llama-style model) end to end in simulation, int8, matching the Python model bit for bit
- [ ] stories15M on the ZCU104, weights streamed from DDR4 instead of on-chip memory
- [ ] Qwen3-0.6B, a real chat model, running one request at a time on the board
- [ ] Batching, measuring throughput and multiplier usage as batch size grows
- [ ] Prefill (whole prompt at once) and a hardware scheduler so requests can join and leave
- [ ] KV cache split between on-chip memory for recent tokens and DDR4 for older ones
- [ ] 8-bit and 16-bit floating point multipliers next to int8, compared on accuracy and area
- [ ] Compute tile through an open-source ASIC flow, then a real tapeout on a shuttle run
