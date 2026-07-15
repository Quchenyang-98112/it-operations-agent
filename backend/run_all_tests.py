"""分批运行故障场景测试"""
import asyncio, httpx, sys, io, time
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

API = 'http://localhost:8000/api/v1'

async def run_one(c, sid):
    t0 = time.time()
    r = await c.post(f'{API}/simulator/run/{sid}')
    d = r.json()
    et = time.time() - t0
    return d, et

async def main():
    print("=" * 55)
    print("  IT-Ops Agent - Fault Simulation Test")
    print("=" * 55)

    async with httpx.AsyncClient(timeout=300) as c:
        # Reset data
        await c.post(f'{API}/simulator/reset')
        print("  [OK] Data reset\n")

        # Run first 4 key scenarios
        scenarios_to_run = [(1,"CPU overload"), (3,"Memory leak"), (5,"Disk full"), (10,"Cooling failure")]
        
        results = []
        for sid, label in scenarios_to_run:
            d, et = await run_one(c, sid)
            sev = d.get('fault_severity', 'none')
            status = 'DETECTED' if d['fault_detected'] else 'CLEAN'
            print(f"  [{status}] #{sid:>2} [{sev:>8}] {d['scenario_name']} ({et:.1f}s)")
            if d['fault_detected']:
                for a in d.get('approvals', []):
                    print(f"         Step{a['step_number']}: {a['agent_proposal']}")
            results.append(d)
            print()

        # Stats
        detected = sum(1 for r in results if r['fault_detected'])
        print(f"{'='*55}")
        print(f"  Result: {detected}/{len(results)} faults detected")
        
        sr = await c.get(f'{API}/dashboard/stats')
        s = sr.json()
        print(f"  Dashboard: {s['faults']['active']} active | {s['pending_approvals']} pending")
        print(f"{'='*55}")
        print(f"\n  More tests:")
        print(f"    Web UI:  http://localhost:8000/test")
        print(f"    CLI:     python fault_simulator.py --all")
        print(f"    Single:  python fault_simulator.py --scenario N")

asyncio.run(main())
