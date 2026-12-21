import cocotb, random, os
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge
from golden_model import matrixMultiplier, requantizeMatrix, generateMatrix, constMatrix, identityMatrix

# dims must match the RTL params (set via Makefile COMPILE_ARGS)
M = int(os.environ.get("M", 4))
N = int(os.environ.get("N", 4))
K = int(os.environ.get("K", 4))

WIDTH = 8 # int8 operands
ACC_WIDTH = 32 # int32 results
RQ_MULT_MAX = 2**16 - 1 # rq_mult is a 16-bit unsigned port
RQ_SHIFT_MAX = 2**5 - 1 # rq_shift is a 5-bit port

########## helpers ##########

def toBits(value: int, bits: int):
    # signed python int -> two's complement bit pattern the port expects
    return value & ((1 << bits) - 1)

def toSigned(value: int, bits: int):
    # two's complement bit pattern -> signed python int
    return value - (1 << bits) if value >= (1 << (bits - 1)) else value

def sliceCols(mat: list, start: int, count: int):
    return [ row[start:start+count] for row in mat ]

def sliceRows(mat: list, start: int, count: int):
    return mat[start:start+count]

async def resetDut(dut):
    dut.rst.value = 1 # held from time 0, before the first clock edge, like power-on
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())

    dut.s_axis_tvalid.value = 0
    dut.s_axis_tlast.value = 0
    dut.s_axis_tuser.value = 1
    dut.s_axis_tdata.value = 0
    dut.m_axis_tready.value = 0
    dut.rq_en.value = 0
    dut.rq_mult.value = 1
    dut.rq_shift.value = 0

    await pulseReset(dut)

async def pulseReset(dut):
    # several edges, not one: the first edge lands at time 0 with everything still settling
    dut.rst.value = 1
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst.value = 0
    await RisingEdge(dut.clk)

def setRequant(dut, enable: bool, mult: int = 1, shift: int = 0):
    # only called between operations, like a CSR write from software
    dut.rq_en.value = int(enable)
    dut.rq_mult.value = mult
    dut.rq_shift.value = shift

async def streamMatrixIn(dut, mat: list, is_last_matrix: bool, last_tile: bool):
    rows = len(mat)
    cols = len(mat[0])

    for row in range(rows):
        for col in range(cols):
            if random.random() < 0.25: # input-side gaps: the sender isn't always ready either
                dut.s_axis_tvalid.value = 0
                for _ in range(random.randint(1, 3)):
                    await RisingEdge(dut.clk)

            dut.s_axis_tdata.value = toBits(mat[row][col], WIDTH)
            dut.s_axis_tvalid.value = 1
            dut.s_axis_tlast.value = (is_last_matrix and row==rows-1 and col==cols-1)
            dut.s_axis_tuser.value = int(last_tile) # held for the whole frame, sampled on the first beat

            cycles = 0
            while True:
                await RisingEdge(dut.clk)
                cycles += 1
                if cycles > 1000:
                    raise Exception(f"Timeout waiting for s_axis_tready at row={row} col={col}")
                if dut.s_axis_tready.value:
                    break

            dut.s_axis_tvalid.value = 0
            dut.s_axis_tlast.value = 0

async def readHardwareResult(dut, m, k):
    flatResult = []

    cycles = 0
    while True:
        dut.m_axis_tready.value = 1 if random.random() < 0.5 else 0 # lets us test backpressure
        await RisingEdge(dut.clk)
        cycles += 1
        if cycles > 1000:
            raise Exception(f"Timeout waiting for m_axis_tvalid after {cycles} cycles")
        if dut.m_axis_tvalid.value and dut.m_axis_tready.value:
            flatResult.append(toSigned(int(dut.m_axis_tdata.value), ACC_WIDTH))
            if dut.m_axis_tlast.value:
                break

    dut.m_axis_tready.value = 0
    return [ flatResult[r*k:(r+1)*k] for r in range(m)]

async def runTile(dut, matA: list, matB: list, last_tile: bool):
    # one operation: A tile then B tile in a single frame. only a last tile produces output
    await streamMatrixIn(dut, matA, False, last_tile)
    await streamMatrixIn(dut, matB, True, last_tile)
    if last_tile:
        result = await readHardwareResult(dut, M, K)
        await waitIdle(dut)
        return result
    return None

async def waitIdle(dut):
    # the engine is idle (back in LOAD) once it accepts operands again. a driver must wait for this
    # before writing config, since the last result beat lands a couple of cycles before COMPUTE ends
    cycles = 0
    while not dut.s_axis_tready.value:
        await RisingEdge(dut.clk)
        cycles += 1
        if cycles > 100:
            raise Exception("Timeout waiting for the engine to return to LOAD")

async def runReduction(dut, matA: list, matB: list):
    # A is M x (N*tiles), B is (N*tiles) x K. the array only holds N of the shared dimension,
    # so walk it in N-wide tiles and let the PEs accumulate across them
    tiles = len(matA[0]) // N
    result = None
    for tile in range(tiles):
        aTile = sliceCols(matA, tile*N, N)
        bTile = sliceRows(matB, tile*N, N)
        result = await runTile(dut, aTile, bTile, tile == tiles-1)
    return result

def checkFrame(dut, label: str):
    assert dut.frame_error.value == 0, f"frame_error asserted on {label}"

def calibratedRequant(matC: list, headroom: float):
    # pick a scale that maps the largest |entry| to about 127*headroom, like per-tensor calibration.
    # headroom > 1 forces some saturation, < 1 leaves margin
    peak = max(1, max(abs(v) for row in matC for v in row))
    shift = random.randint(8, 24) # 8..24 keeps mult inside 16 bits for typical peaks
    mult = round(127 * headroom * 2**shift / peak)
    while mult > RQ_MULT_MAX: # peak too small for this shift, back off
        shift -= 1
        mult = round(127 * headroom * 2**shift / peak)
    return max(1, mult), shift

########## tests ##########

@cocotb.test()
async def testMatrixMultiplier(dut): # async so we can wait for clock edge to happen
    # random signed int8 single-tile multiplies, back to back with no reset in between
    await resetDut(dut)

    for testRun in range(100):
        matA = generateMatrix(M, N, WIDTH)
        matB = generateMatrix(N, K, WIDTH)

        softwareResult = matrixMultiplier(matA, matB)
        hardwareResult = await runTile(dut, matA, matB, True)

        assert softwareResult == hardwareResult, f"Error on trial {testRun}. Hardware: {hardwareResult}, Software: {softwareResult}"
        checkFrame(dut, f"trial {testRun}")

@cocotb.test()
async def testEdgeCases(dut):
    # the corners of int8: largest positive product, most negative product, zeros, identity, sign mixing
    await resetDut(dut)

    cases = [
        ("all zeros", constMatrix(M, N, 0), constMatrix(N, K, 0)),
        ("all +127", constMatrix(M, N, 127), constMatrix(N, K, 127)),
        ("all -128 (largest positive product)", constMatrix(M, N, -128), constMatrix(N, K, -128)),
        ("-128 x +127 (most negative product)", constMatrix(M, N, -128), constMatrix(N, K, 127)),
        ("-1 x -1", constMatrix(M, N, -1), constMatrix(N, K, -1)),
        ("alternating signs", [ [(-128 if (r+c) % 2 else 127) for c in range(N)] for r in range(M) ],
            [ [(127 if (r+c) % 2 else -128) for c in range(K)] for r in range(N) ]),
    ]
    if M == N:
        cases.append(("identity x random", identityMatrix(N), generateMatrix(N, K, WIDTH)))

    for label, matA, matB in cases:
        softwareResult = matrixMultiplier(matA, matB)
        hardwareResult = await runTile(dut, matA, matB, True)
        assert softwareResult == hardwareResult, f"Error on {label}. Hardware: {hardwareResult}, Software: {softwareResult}"
        checkFrame(dut, label)

@cocotb.test()
async def testTiledReduction(dut):
    # shared dimension longer than the array: N*tiles, accumulated across 2..8 tiles
    await resetDut(dut)

    for testRun in range(40):
        tiles = random.randint(2, 8)
        matA = generateMatrix(M, N*tiles, WIDTH)
        matB = generateMatrix(N*tiles, K, WIDTH)

        softwareResult = matrixMultiplier(matA, matB)
        hardwareResult = await runReduction(dut, matA, matB)

        assert softwareResult == hardwareResult, f"Error on trial {testRun} ({tiles} tiles). Hardware: {hardwareResult}, Software: {softwareResult}"
        checkFrame(dut, f"trial {testRun}")

    # worst case magnitude across tiles: every product is +16384
    tiles = 8
    matA = constMatrix(M, N*tiles, -128)
    matB = constMatrix(N*tiles, K, -128)
    assert matrixMultiplier(matA, matB) == await runReduction(dut, matA, matB), "Error on worst-case tiled accumulation"

@cocotb.test()
async def testLargeMatmul(dut):
    # (4M x 4N) * (4N x 4K) on an M x K array: tile the output, reduce each tile over the shared dimension.
    # same job a driver does when a layer is bigger than the hardware
    await resetDut(dut)

    rowTiles, sharedTiles, colTiles = 4, 4, 4
    matA = generateMatrix(M*rowTiles, N*sharedTiles, WIDTH)
    matB = generateMatrix(N*sharedTiles, K*colTiles, WIDTH)
    softwareResult = matrixMultiplier(matA, matB)

    hardwareResult = [ [None]*(K*colTiles) for _ in range(M*rowTiles) ]
    for bi in range(rowTiles):
        for bj in range(colTiles):
            aRows = sliceRows(matA, bi*M, M)
            bCols = sliceCols(matB, bj*K, K)
            block = await runReduction(dut, aRows, bCols)
            for r in range(M):
                for c in range(K):
                    hardwareResult[bi*M + r][bj*K + c] = block[r][c]

    assert softwareResult == hardwareResult, "Error on tiled large matmul"
    checkFrame(dut, "large matmul")

@cocotb.test()
async def testRequantize(dut):
    # int32 -> int8 output path: calibrated scales (some saturate), random wide scales, and shift = 0
    await resetDut(dut)
    saturated = 0
    total = 0

    for testRun in range(60):
        matA = generateMatrix(M, N, WIDTH)
        matB = generateMatrix(N, K, WIDTH)
        matC = matrixMultiplier(matA, matB)

        if testRun % 3 == 0:
            mult, shift = calibratedRequant(matC, random.uniform(0.5, 1.0))
        elif testRun % 3 == 1:
            mult, shift = calibratedRequant(matC, random.uniform(1.0, 3.0))
        else:
            mult, shift = random.randint(0, RQ_MULT_MAX), random.randint(0, RQ_SHIFT_MAX)

        setRequant(dut, True, mult, shift)
        softwareResult = requantizeMatrix(matC, mult, shift)
        hardwareResult = await runTile(dut, matA, matB, True)

        assert softwareResult == hardwareResult, f"Error on trial {testRun} (mult={mult}, shift={shift}). Hardware: {hardwareResult}, Software: {softwareResult}"
        checkFrame(dut, f"trial {testRun}")
        saturated += sum(v in (-128, 127) for row in softwareResult for v in row)
        total += M*K

    # rounding ties: acc * mult lands exactly on .5 for odd values with shift 1
    setRequant(dut, True, 1, 1)
    matA = [ [(-3 if (r+c) % 2 else 3) for c in range(N)] for r in range(M) ]
    matB = identityMatrix(N) if N == K else generateMatrix(N, K, WIDTH)
    assert requantizeMatrix(matrixMultiplier(matA, matB), 1, 1) == await runTile(dut, matA, matB, True), "Error on rounding ties"

    # back to raw int32 output
    setRequant(dut, False)
    matA = generateMatrix(M, N, WIDTH)
    matB = generateMatrix(N, K, WIDTH)
    assert matrixMultiplier(matA, matB) == await runTile(dut, matA, matB, True), "Error after disabling requant"

    dut._log.info(f"requant: {saturated}/{total} outputs saturated")
    assert 0 < saturated < total, "requant stimulus never or always saturated, so one side is untested"

@cocotb.test()
async def testMixedSequence(dut):
    # random mix of single tiles, tiled reductions and requantized outputs with no reset in between.
    # catches state from one kind of operation leaking into the next
    await resetDut(dut)

    for testRun in range(60):
        kind = random.choice(["single", "tiled", "requant", "tiled_requant"])
        tiles = 1 if kind in ("single", "requant") else random.randint(2, 4)
        matA = generateMatrix(M, N*tiles, WIDTH)
        matB = generateMatrix(N*tiles, K, WIDTH)
        matC = matrixMultiplier(matA, matB)

        if "requant" in kind:
            mult, shift = calibratedRequant(matC, random.uniform(0.5, 2.0))
            setRequant(dut, True, mult, shift)
            softwareResult = requantizeMatrix(matC, mult, shift)
        else:
            setRequant(dut, False)
            softwareResult = matC

        hardwareResult = await runReduction(dut, matA, matB)
        assert softwareResult == hardwareResult, f"Error on trial {testRun} ({kind}). Hardware: {hardwareResult}, Software: {softwareResult}"
        checkFrame(dut, f"trial {testRun}")

@cocotb.test()
async def testFrameError(dut):
    # a tlast on the wrong beat must raise frame_error, keep it through later good operations,
    # and only reset clears it. the data still comes out right: the beat count ends loading, not tlast
    await resetDut(dut)

    # tlast at the end of A as well as B (the D-15 testbench bug)
    matA = generateMatrix(M, N, WIDTH)
    matB = generateMatrix(N, K, WIDTH)
    await streamMatrixIn(dut, matA, True, True)
    await streamMatrixIn(dut, matB, True, True)
    hardwareResult = await readHardwareResult(dut, M, K)
    await waitIdle(dut)
    assert dut.frame_error.value == 1, "early tlast did not raise frame_error"
    assert matrixMultiplier(matA, matB) == hardwareResult, "data wrong after an early tlast"

    # a clean operation afterwards: correct result, error still flagged
    matA = generateMatrix(M, N, WIDTH)
    matB = generateMatrix(N, K, WIDTH)
    assert matrixMultiplier(matA, matB) == await runTile(dut, matA, matB, True), "data wrong after a bad frame"
    assert dut.frame_error.value == 1, "frame_error cleared by a later operation"

    # only reset clears it
    await pulseReset(dut)
    assert dut.frame_error.value == 0, "reset did not clear frame_error"

    # missing tlast on the last beat is the other way to get it wrong
    matA = generateMatrix(M, N, WIDTH)
    matB = generateMatrix(N, K, WIDTH)
    await streamMatrixIn(dut, matA, False, True)
    await streamMatrixIn(dut, matB, False, True)
    hardwareResult = await readHardwareResult(dut, M, K)
    await waitIdle(dut)
    assert dut.frame_error.value == 1, "missing tlast did not raise frame_error"
    assert matrixMultiplier(matA, matB) == hardwareResult, "data wrong after a missing tlast"
