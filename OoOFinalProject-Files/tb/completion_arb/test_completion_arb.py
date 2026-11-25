# test_completion_arb.py - Comprehensive Cocotb testbench for completion_arb.sv
import itertools
import random
import cocotb
from cocotb.triggers import Timer

UNITS = ["lsu", "csr", "br", "alu0", "alu1", "alu2"]
PRIORITY_ORDER = ["lsu", "csr", "br", "alu0", "alu1", "alu2"]
UNIT_INDEX = {name: idx for idx, name in enumerate(PRIORITY_ORDER)}

def pack_result(tag=0, wb=1, pdst=0, value=0, under_branch=0):
    val = (tag & 0x3F) << 40
    val |= (wb & 1) << 39
    val |= (pdst & 0x3F) << 33
    val |= (value & 0xFFFFFFFF) << 1
    val |= (under_branch & 1)
    return val

def unpack_result(bits):
    bits = int(bits)
    return {
        "tag": (bits >> 40) & 0x3F,
        "wb": (bits >> 39) & 1,
        "pdst": (bits >> 33) & 0x3F,
        "value": (bits >> 1) & 0xFFFFFFFF,
        "under_branch": bits & 1,
    }

async def clear_all(dut):
    dut.branch_mispredict_i.value = 0
    for u in UNITS:
        getattr(dut, f"{u}_valid_i").value = 0
        getattr(dut, f"{u}_result_i").value = 0
    await Timer(1, unit="ns")


@cocotb.test()
async def test_idle(dut):
    """Verify that when no unit is valid, both channels and writebacks are inactive."""
    await clear_all(dut)
    assert int(dut.completion_valid_0_o.value) == 0
    assert int(dut.completion_valid_1_o.value) == 0
    assert int(dut.prf_we_0_o.value) == 0
    assert int(dut.prf_we_1_o.value) == 0
    assert int(dut.rt_wb_valid_0_o.value) == 0
    assert int(dut.rt_wb_valid_1_o.value) == 0
    for u in UNITS:
        assert int(getattr(dut, f"{u}_ready_o").value) == 0


@cocotb.test()
async def test_single_source_completions(dut):
    """1. Single-source completion for each of the 6 functional units."""
    await clear_all(dut)

    for idx, u in enumerate(UNITS):
        tag = 10 + idx
        pdst = 20 + idx
        val = 0xA000 + idx
        payload = pack_result(tag=tag, wb=1, pdst=pdst, value=val, under_branch=0)

        getattr(dut, f"{u}_valid_i").value = 1
        getattr(dut, f"{u}_result_i").value = payload
        await Timer(1, unit="ns")

        # Ready checks
        assert int(getattr(dut, f"{u}_ready_o").value) == 1, f"{u} must receive ready=1"
        for other in UNITS:
            if other != u:
                assert int(getattr(dut, f"{other}_ready_o").value) == 0, f"{other} must receive ready=0"

        # Channel 0 checks
        assert int(dut.completion_valid_0_o.value) == 1
        res0 = unpack_result(dut.completion_0_o.value)
        assert res0["tag"] == tag
        assert res0["pdst"] == pdst
        assert res0["value"] == val
        assert res0["wb"] == 1
        assert res0["under_branch"] == 0

        # PRF & Ready Table Port 0
        assert int(dut.prf_we_0_o.value) == 1
        assert int(dut.prf_waddr_0_o.value) == pdst
        assert int(dut.prf_wdata_0_o.value) == val
        assert int(dut.rt_wb_valid_0_o.value) == 1
        assert int(dut.rt_wb_pdst_0_o.value) == pdst
        assert int(dut.rt_wb_under_branch_0_o.value) == 0

        # Channel 1 should be idle
        assert int(dut.completion_valid_1_o.value) == 0
        assert int(dut.prf_we_1_o.value) == 0
        assert int(dut.rt_wb_valid_1_o.value) == 0

        # Reset for next unit
        getattr(dut, f"{u}_valid_i").value = 0
        getattr(dut, f"{u}_result_i").value = 0


@cocotb.test()
async def test_all_two_source_combinations(dut):
    """2. Two-source simultaneous completion across all 15 priority combinations."""
    await clear_all(dut)

    for u1, u2 in itertools.combinations(PRIORITY_ORDER, 2):
        # u1 has higher priority than u2
        payload1 = pack_result(tag=1, wb=1, pdst=10, value=0x1111, under_branch=0)
        payload2 = pack_result(tag=2, wb=1, pdst=20, value=0x2222, under_branch=0)

        getattr(dut, f"{u1}_valid_i").value = 1
        getattr(dut, f"{u1}_result_i").value = payload1
        getattr(dut, f"{u2}_valid_i").value = 1
        getattr(dut, f"{u2}_result_i").value = payload2
        await Timer(1, unit="ns")

        # Ready checks
        assert int(getattr(dut, f"{u1}_ready_o").value) == 1, f"{u1} should win channel 0"
        assert int(getattr(dut, f"{u2}_ready_o").value) == 1, f"{u2} should win channel 1"
        for other in UNITS:
            if other not in (u1, u2):
                assert int(getattr(dut, f"{other}_ready_o").value) == 0

        # Channel 0 (winner 1)
        assert int(dut.completion_valid_0_o.value) == 1
        res0 = unpack_result(dut.completion_0_o.value)
        assert res0["tag"] == 1
        assert res0["pdst"] == 10
        assert res0["value"] == 0x1111
        assert int(dut.prf_we_0_o.value) == 1
        assert int(dut.prf_waddr_0_o.value) == 10
        assert int(dut.prf_wdata_0_o.value) == 0x1111

        # Channel 1 (winner 2)
        assert int(dut.completion_valid_1_o.value) == 1
        res1 = unpack_result(dut.completion_1_o.value)
        assert res1["tag"] == 2
        assert res1["pdst"] == 20
        assert res1["value"] == 0x2222
        assert int(dut.prf_we_1_o.value) == 1
        assert int(dut.prf_waddr_1_o.value) == 20
        assert int(dut.prf_wdata_1_o.value) == 0x2222

        # Clear
        getattr(dut, f"{u1}_valid_i").value = 0
        getattr(dut, f"{u1}_result_i").value = 0
        getattr(dut, f"{u2}_valid_i").value = 0
        getattr(dut, f"{u2}_result_i").value = 0


@cocotb.test()
async def test_multi_source_priority_and_backpressure(dut):
    """3. Verify 3-to-6 simultaneous completions: highest 2 win, losing units backpressured."""
    await clear_all(dut)

    # All 6 units valid simultaneously
    for idx, u in enumerate(PRIORITY_ORDER):
        payload = pack_result(tag=idx, wb=1, pdst=idx, value=0x1000 + idx, under_branch=0)
        getattr(dut, f"{u}_valid_i").value = 1
        getattr(dut, f"{u}_result_i").value = payload
    await Timer(1, unit="ns")

    # Priority: LSU (0) > CSR (1) > Branch (2) > ALU0 (3) > ALU1 (4) > ALU2 (5)
    # Winners must be LSU (chan 0) and CSR (chan 1)
    assert int(dut.lsu_ready_o.value) == 1
    assert int(dut.csr_ready_o.value) == 1
    assert int(dut.br_ready_o.value) == 0
    assert int(dut.alu0_ready_o.value) == 0
    assert int(dut.alu1_ready_o.value) == 0
    assert int(dut.alu2_ready_o.value) == 0

    res0 = unpack_result(dut.completion_0_o.value)
    assert res0["tag"] == 0  # LSU
    res1 = unpack_result(dut.completion_1_o.value)
    assert res1["tag"] == 1  # CSR

    # Now drop LSU: winners must become CSR (chan 0) and Branch (chan 1)
    dut.lsu_valid_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.lsu_ready_o.value) == 0
    assert int(dut.csr_ready_o.value) == 1
    assert int(dut.br_ready_o.value) == 1
    assert int(dut.alu0_ready_o.value) == 0
    assert int(dut.alu1_ready_o.value) == 0
    assert int(dut.alu2_ready_o.value) == 0

    res0 = unpack_result(dut.completion_0_o.value)
    assert res0["tag"] == 1  # CSR
    res1 = unpack_result(dut.completion_1_o.value)
    assert res1["tag"] == 2  # Branch

    # Drop CSR: winners must become Branch (chan 0) and ALU0 (chan 1)
    dut.csr_valid_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.br_ready_o.value) == 1
    assert int(dut.alu0_ready_o.value) == 1
    assert int(dut.alu1_ready_o.value) == 0
    assert int(dut.alu2_ready_o.value) == 0

    res0 = unpack_result(dut.completion_0_o.value)
    assert res0["tag"] == 2  # Branch
    res1 = unpack_result(dut.completion_1_o.value)
    assert res1["tag"] == 3  # ALU0

    # Drop Branch: winners must become ALU0 (chan 0) and ALU1 (chan 1)
    dut.br_valid_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.alu0_ready_o.value) == 1
    assert int(dut.alu1_ready_o.value) == 1
    assert int(dut.alu2_ready_o.value) == 0

    res0 = unpack_result(dut.completion_0_o.value)
    assert res0["tag"] == 3  # ALU0
    res1 = unpack_result(dut.completion_1_o.value)
    assert res1["tag"] == 4  # ALU1

    # Drop ALU0: winners must become ALU1 (chan 0) and ALU2 (chan 1)
    dut.alu0_valid_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.alu1_ready_o.value) == 1
    assert int(dut.alu2_ready_o.value) == 1

    res0 = unpack_result(dut.completion_0_o.value)
    assert res0["tag"] == 4  # ALU1
    res1 = unpack_result(dut.completion_1_o.value)
    assert res1["tag"] == 5  # ALU2


@cocotb.test()
async def test_mispredict_squashing(dut):
    """4. Mispredict squashing: results under unresolved branch are dropped on mispredict."""
    await clear_all(dut)

    # LSU is speculative, CSR is non-speculative, ALU0 is speculative
    dut.lsu_valid_i.value = 1
    dut.lsu_result_i.value = pack_result(tag=10, wb=1, pdst=15, value=0xAAAA, under_branch=1)

    dut.csr_valid_i.value = 1
    dut.csr_result_i.value = pack_result(tag=20, wb=1, pdst=25, value=0xBBBB, under_branch=0)

    dut.alu0_valid_i.value = 1
    dut.alu0_result_i.value = pack_result(tag=30, wb=1, pdst=35, value=0xCCCC, under_branch=1)

    # Without mispredict: LSU wins chan 0, CSR wins chan 1, ALU0 blocked
    dut.branch_mispredict_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.lsu_ready_o.value) == 1
    assert int(dut.csr_ready_o.value) == 1
    assert int(dut.alu0_ready_o.value) == 0
    assert unpack_result(dut.completion_0_o.value)["tag"] == 10
    assert unpack_result(dut.completion_1_o.value)["tag"] == 20

    # Assert branch mispredict: speculative LSU and ALU0 are squashed!
    # Non-speculative CSR promotes to Channel 0.
    dut.branch_mispredict_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.lsu_ready_o.value) == 0, "Speculative LSU must be squashed (ready=0)"
    assert int(dut.csr_ready_o.value) == 1, "Non-speculative CSR must win channel 0"
    assert int(dut.alu0_ready_o.value) == 0, "Speculative ALU0 must be squashed (ready=0)"

    assert int(dut.completion_valid_0_o.value) == 1
    assert unpack_result(dut.completion_0_o.value)["tag"] == 20
    assert int(dut.completion_valid_1_o.value) == 0

    # If all valid units are speculative during mispredict: everything is squashed
    dut.csr_valid_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.completion_valid_0_o.value) == 0
    assert int(dut.completion_valid_1_o.value) == 0
    assert int(dut.prf_we_0_o.value) == 0
    assert int(dut.prf_we_1_o.value) == 0
    assert int(dut.rt_wb_valid_0_o.value) == 0
    assert int(dut.rt_wb_valid_1_o.value) == 0


@cocotb.test()
async def test_stores_no_writeback(dut):
    """5. Stores (writeback_valid == 0) output to CDB for ROB, but gate PRF & Ready Table."""
    await clear_all(dut)

    # Store in LSU (wb=0) and ALU op in ALU0 (wb=1)
    dut.lsu_valid_i.value = 1
    dut.lsu_result_i.value = pack_result(tag=5, wb=0, pdst=0, value=0xCAFE, under_branch=0)

    dut.alu0_valid_i.value = 1
    dut.alu0_result_i.value = pack_result(tag=6, wb=1, pdst=16, value=0xBEEF, under_branch=0)

    await Timer(1, unit="ns")

    # Both ready
    assert int(dut.lsu_ready_o.value) == 1
    assert int(dut.alu0_ready_o.value) == 1

    # Channel 0: Store completed for ROB
    assert int(dut.completion_valid_0_o.value) == 1
    res0 = unpack_result(dut.completion_0_o.value)
    assert res0["tag"] == 5
    assert res0["wb"] == 0
    assert res0["value"] == 0xCAFE

    # Channel 0 PRF and RT writeback MUST BE 0!
    assert int(dut.prf_we_0_o.value) == 0, "Store must not trigger PRF write"
    assert int(dut.rt_wb_valid_0_o.value) == 0, "Store must not trigger Ready Table update"

    # Channel 1: ALU result
    assert int(dut.completion_valid_1_o.value) == 1
    res1 = unpack_result(dut.completion_1_o.value)
    assert res1["tag"] == 6
    assert res1["wb"] == 1
    assert res1["pdst"] == 16
    assert res1["value"] == 0xBEEF

    # Channel 1 PRF and RT writeback MUST BE 1
    assert int(dut.prf_we_1_o.value) == 1
    assert int(dut.prf_waddr_1_o.value) == 16
    assert int(dut.prf_wdata_1_o.value) == 0xBEEF
    assert int(dut.rt_wb_valid_1_o.value) == 1
    assert int(dut.rt_wb_pdst_1_o.value) == 16


@cocotb.test()
async def test_randomized_stress_scoreboard(dut):
    """6. 1,000 cycles of randomized multi-unit completions against Python reference model."""
    await clear_all(dut)

    for cycle in range(1000):
        mispredict = random.choice([0, 1])
        dut.branch_mispredict_i.value = mispredict

        unit_requests = {}
        for idx, u in enumerate(PRIORITY_ORDER):
            valid = random.choice([0, 0, 1])  # ~33% active
            wb = random.choice([0, 1, 1])     # ~67% has writeback
            tag = random.randint(0, 63)
            pdst = random.randint(0, 63)
            val = random.randint(0, 0xFFFFFFFF)
            under_br = random.choice([0, 1])

            payload = pack_result(tag=tag, wb=wb, pdst=pdst, value=val, under_branch=under_br)
            getattr(dut, f"{u}_valid_i").value = valid
            getattr(dut, f"{u}_result_i").value = payload

            effective = valid and not (mispredict and under_br)
            unit_requests[u] = {
                "valid": valid,
                "effective": effective,
                "payload": {
                    "tag": tag,
                    "wb": wb,
                    "pdst": pdst,
                    "value": val,
                    "under_branch": under_br,
                }
            }

        await Timer(1, unit="ns")

        # Python reference arbitration
        effective_units = [u for u in PRIORITY_ORDER if unit_requests[u]["effective"]]

        winner0 = effective_units[0] if len(effective_units) > 0 else None
        winner1 = effective_units[1] if len(effective_units) > 1 else None

        # Check ready signals
        for u in PRIORITY_ORDER:
            expected_ready = 1 if (u in (winner0, winner1)) else 0
            got_ready = int(getattr(dut, f"{u}_ready_o").value)
            assert got_ready == expected_ready, (
                f"Cycle {cycle}: {u} ready mismatch: got {got_ready}, expected {expected_ready}"
            )

        # Check Channel 0
        if winner0:
            assert int(dut.completion_valid_0_o.value) == 1
            got0 = unpack_result(dut.completion_0_o.value)
            exp0 = unit_requests[winner0]["payload"]
            assert got0["tag"] == exp0["tag"]
            assert got0["wb"] == exp0["wb"]
            assert got0["pdst"] == exp0["pdst"]
            assert got0["value"] == exp0["value"]
            assert got0["under_branch"] == exp0["under_branch"]

            assert int(dut.prf_we_0_o.value) == exp0["wb"]
            if exp0["wb"]:
                assert int(dut.prf_waddr_0_o.value) == exp0["pdst"]
                assert int(dut.prf_wdata_0_o.value) == exp0["value"]
                assert int(dut.rt_wb_valid_0_o.value) == 1
                assert int(dut.rt_wb_pdst_0_o.value) == exp0["pdst"]
                assert int(dut.rt_wb_under_branch_0_o.value) == exp0["under_branch"]
            else:
                assert int(dut.rt_wb_valid_0_o.value) == 0
        else:
            assert int(dut.completion_valid_0_o.value) == 0
            assert int(dut.prf_we_0_o.value) == 0
            assert int(dut.rt_wb_valid_0_o.value) == 0

        # Check Channel 1
        if winner1:
            assert int(dut.completion_valid_1_o.value) == 1
            got1 = unpack_result(dut.completion_1_o.value)
            exp1 = unit_requests[winner1]["payload"]
            assert got1["tag"] == exp1["tag"]
            assert got1["wb"] == exp1["wb"]
            assert got1["pdst"] == exp1["pdst"]
            assert got1["value"] == exp1["value"]
            assert got1["under_branch"] == exp1["under_branch"]

            assert int(dut.prf_we_1_o.value) == exp1["wb"]
            if exp1["wb"]:
                assert int(dut.prf_waddr_1_o.value) == exp1["pdst"]
                assert int(dut.prf_wdata_1_o.value) == exp1["value"]
                assert int(dut.rt_wb_valid_1_o.value) == 1
                assert int(dut.rt_wb_pdst_1_o.value) == exp1["pdst"]
                assert int(dut.rt_wb_under_branch_1_o.value) == exp1["under_branch"]
            else:
                assert int(dut.rt_wb_valid_1_o.value) == 0
        else:
            assert int(dut.completion_valid_1_o.value) == 0
            assert int(dut.prf_we_1_o.value) == 0
            assert int(dut.rt_wb_valid_1_o.value) == 0
