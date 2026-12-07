"""Measure the real memory footprint of clinic-* services (ADR 0002, ADR 0015). Operator tool.

For each named container, reports:
- gpu_mib: `nvidia-smi --query-compute-apps` allocations of host PIDs inside the container's cgroup
  (GPU allocations are NOT charged to the memory cgroup on GB10, ADR 0002 survey);
- anon_mib / file_mib / current_mib: the container cgroup (host-side process memory, page cache);
- footprint_gib = (gpu + anon + shmem) / 1024: memory the kernel cannot reclaim from the service.
Plus the pool: MemAvailable and swap used. `--start SERVICE...` starts the given compose services
(profile models), waits for healthy, and reports the MemAvailable drop. Only clinic-* containers.

    uv run python -m scripts.serving.measure --label idle
    uv run python -m scripts.serving.measure --start llm --label llm-tuned --out eval/serving/x.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = [
    "docker",
    "compose",
    "-f",
    str(REPO / "deploy" / "compose.yaml"),
    "--profile",
    "standalone-4b",
]
CGROOT = Path("/sys/fs/cgroup/system.slice")


def meminfo() -> dict[str, float]:
    vals = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        vals[k] = int(v.split()[0]) / 1048576
    return {
        "mem_available_gib": round(vals["MemAvailable"], 2),
        "swap_used_gib": round(vals["SwapTotal"] - vals["SwapFree"], 2),
    }


def gpu_apps() -> dict[int, int]:
    out = subprocess.run(  # noqa: S603
        ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],  # noqa: S607, E501
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    apps = {}
    for line in out.strip().splitlines():
        pid, mib = (x.strip() for x in line.split(","))
        apps[int(pid)] = int(mib)
    return apps


def container_id(name: str) -> str | None:
    r = subprocess.run(  # noqa: S603
        ["docker", "inspect", "-f", "{{.Id}}", name],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return r.stdout.strip() or None


def container_stats(name: str, apps: dict[int, int]) -> dict | None:
    if not name.startswith("clinic-"):
        raise ValueError("only clinic-* containers")
    cid = container_id(name)
    if not cid:
        return None
    cg = CGROOT / f"docker-{cid}.scope"
    if not cg.exists():
        return None
    stat = dict(line.split() for line in (cg / "memory.stat").read_text().splitlines())
    gpu = 0
    for pid, mib in apps.items():
        try:
            if cid in Path(f"/proc/{pid}/cgroup").read_text():
                gpu += mib
        except OSError:
            continue
    anon = (int(stat["anon"]) + int(stat.get("shmem", 0))) / 1048576  # shmem: PG shared_buffers
    return {
        "gpu_mib": gpu,
        "anon_shmem_mib": round(anon),
        "file_mib": round(int(stat["file"]) / 1048576),
        "current_mib": round(int((cg / "memory.current").read_text()) / 1048576),
        "peak_mib": round(int((cg / "memory.peak").read_text()) / 1048576)
        if (cg / "memory.peak").exists()
        else None,
        "footprint_gib": round((gpu + anon) / 1024, 2),
    }


def snapshot(names: list[str]) -> dict:
    apps = gpu_apps()
    return {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        **meminfo(),
        "containers": {n: container_stats(n, apps) for n in names},
    }


def wait_healthy(names: list[str], timeout_s: float = 900) -> float:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        states = []
        for n in names:
            r = subprocess.run(  # noqa: S603
                ["docker", "inspect", "-f", "{{.State.Status}} {{.State.Health.Status}}", n],  # noqa: S607
                capture_output=True,
                text=True,
                check=False,
            )
            states.append(r.stdout.strip())
        if all(s == "running healthy" for s in states):
            return time.monotonic() - t0
        if any(s.startswith(("exited", "dead")) for s in states):
            raise RuntimeError(f"container exited during start: {states}")
        time.sleep(5)
    raise TimeoutError(f"not healthy after {timeout_s} s")


ALL = ["clinic-llm", "clinic-guard", "clinic-asr", "clinic-tts", "clinic-postgres", "clinic-valkey",
       "clinic-backend", "clinic-gateway"]  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", nargs="*", default=[], help="compose service names (llm, guard)")
    ap.add_argument("--label", required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--settle", type=float, default=20.0)
    args = ap.parse_args()
    before = snapshot(ALL)
    startup = None
    if args.start:
        subprocess.run([*COMPOSE, "up", "-d", *args.start], check=True)  # noqa: S603
        startup = round(wait_healthy([f"clinic-{s}" for s in args.start]), 1)
        time.sleep(args.settle)
    after = snapshot(ALL)
    result = {
        "label": args.label,
        "started": args.start,
        "startup_s": startup,
        "before": before,
        "after": after,
        "mem_available_drop_gib": round(
            before["mem_available_gib"] - after["mem_available_gib"], 2
        ),
        "swap_change_gib": round(after["swap_used_gib"] - before["swap_used_gib"], 2),
    }
    text = json.dumps(result, indent=1)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
    summary = {k: v["footprint_gib"] for k, v in after["containers"].items() if v is not None}
    detail = {k: v for k, v in after["containers"].items() if v}
    out = {
        "label": args.label,
        "startup_s": startup,
        "drop": result["mem_available_drop_gib"],
        "swap_change": result["swap_change_gib"],
        "footprint_gib": summary,
        "detail": detail,
    }
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
