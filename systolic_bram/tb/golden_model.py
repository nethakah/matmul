import random
from fractions import Fraction
from math import floor

INT8_MIN = -128
INT8_MAX = 127

def matrixMultiplier(matA: list, matB: list):
    m = len(matA)       # rows of A
    n = len(matA[0])    # cols of A = rows of B (contraction)
    k = len(matB[0])    # cols of B
    matAB = [ [0 for _ in range(k)] for _ in range(m) ]

    for i in range(m):
        for j in range(k):
            accumulator = 0
            for p in range(n):
                accumulator += matA[i][p]*matB[p][j]
            matAB[i][j] = accumulator
    return matAB

def requantize(acc: int, mult: int, shift: int):
    # exact rational math instead of the RTL's add-half-then-shift, so the two don't share a rounding bug.
    # round half up = floor(x + 1/2), then saturate to int8
    scaled = Fraction(acc * mult, 2**shift)
    rounded = floor(scaled + Fraction(1, 2))
    return max(INT8_MIN, min(INT8_MAX, rounded))

def requantizeMatrix(mat: list, mult: int, shift: int):
    return [ [requantize(v, mult, shift) for v in row] for row in mat ]

def generateMatrix(rows: int, cols: int, bitWidth: int):
    # signed two's complement range, e.g. -128..127 for int8
    lo = -(2**(bitWidth-1))
    hi = 2**(bitWidth-1) - 1
    return [ [random.randint(lo, hi) for _ in range(cols)] for _ in range(rows) ]

def constMatrix(rows: int, cols: int, value: int):
    return [ [value for _ in range(cols)] for _ in range(rows) ]

def identityMatrix(size: int):
    return [ [1 if r == c else 0 for c in range(size)] for r in range(size) ]

if __name__ == "__main__":
    m = 4
    n = 4
    k = 4
    width = 8

    matA = generateMatrix(m, n, width)
    matB = generateMatrix(n, k, width)

    print(f"A = {matA}")
    print(f"B = {matB}")

    matAB = matrixMultiplier(matA, matB)

    print(f"AB = {matAB}")
    print(f"AB requantized (mult=1, shift=8) = {requantizeMatrix(matAB, 1, 8)}")
