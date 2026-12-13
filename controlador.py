#!/usr/bin/env python3
from contextlib import contextmanager
import csv
from dataclasses import dataclass
import errno
import gc
import hashlib
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

try:
    from rich.console import Console
    from rich.progress import (
        BarColumn,
        MofNCompleteColumn,
        Progress,
        SpinnerColumn,
        TaskProgressColumn,
        TextColumn,
        TimeElapsedColumn,
        TimeRemainingColumn,
    )
    from rich.table import Column, Table
except ImportError:
    print(
        "[Error] Falta la librería 'rich'. Instálala con:\n"
        "  - Arch/CachyOS: sudo pacman -S python-rich\n"
        "  - Ubuntu/Debian: sudo apt install python3-rich (o pip install rich)",
        file=sys.stderr,
    )
    sys.exit(1)

console = Console()
CONTROLLER_CORE = 0

STACK_WRAPPER_C_CODE = r"""
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <unistd.h>

int main(int argc, char *argv[]) {
    if (argc < 2) {
        fprintf(stderr, "Uso: %s <ejecutable> [args...]\n", argv[0]);
        return 1;
    }

    const rlim_t target_stack = (rlim_t)(4ULL * 1024ULL * 1024ULL * 1024ULL); // 4 GiB
    struct rlimit rl;

    if (getrlimit(RLIMIT_STACK, &rl) == 0) {
        rlim_t new_soft = target_stack;
        if (rl.rlim_max != RLIM_INFINITY && new_soft > rl.rlim_max) {
            new_soft = rl.rlim_max;
        }
        if (rl.rlim_cur < new_soft) {
            rl.rlim_cur = new_soft;
            if (setrlimit(RLIMIT_STACK, &rl) != 0) {
                perror("setrlimit(RLIMIT_STACK)");
                return 1;
            }
        }
    } else {
        perror("getrlimit(RLIMIT_STACK)");
        return 1;
    }

    execvp(argv[1], &argv[1]);
    perror("execvp");
    return 127;
}
"""


class TwoLineProgress(Progress):
    def __init__(self, header_columns: tuple, bar_columns: tuple, *args, **kwargs) -> None:
        self.header_columns = header_columns
        self.bar_columns = bar_columns
        super().__init__(*header_columns, *bar_columns, *args, **kwargs)

    def make_tasks_table(self, tasks) -> Table:
        outer_table = Table.grid(padding=(0, 0), expand=True)
        for task in tasks:
            if not task.visible:
                continue
            header_cols = [
                Column(no_wrap=False, overflow="fold")
                if isinstance(col, str)
                else col.get_table_column().copy()
                for col in self.header_columns
            ]
            header_grid = Table.grid(*header_cols, padding=(0, 1), expand=True)
            header_grid.add_row(
                *(
                    col.format(task=task) if isinstance(col, str) else col(task)
                    for col in self.header_columns
                )
            )
            outer_table.add_row(header_grid)

            if task.total is not None and self.bar_columns:
                bar_cols = [
                    Column(no_wrap=True)
                    if isinstance(col, str)
                    else col.get_table_column().copy()
                    for col in self.bar_columns
                ]
                bar_grid = Table.grid(Column(width=2), *bar_cols, padding=(0, 1), expand=False)
                bar_grid.add_row(
                    "",
                    *(
                        col.format(task=task) if isinstance(col, str) else col(task)
                        for col in self.bar_columns
                    ),
                )
                outer_table.add_row(bar_grid)
        return outer_table


@dataclass(slots=True)
class ExperimentConfig:
    bin_dir: Path
    data_dir: Path
    output_csv: Path
    seed: int
    cpu_core: int
    cpu_freq_ghz: float
    categoria: str
    prog_iter: str
    prog_rec: str
    iteraciones: int
    min_size: int
    max_size: int
    input_mode: str


@dataclass(slots=True)
class ExecutionTask:
    id_entrada: int
    algoritmo: str
    implementacion: str
    prog_name: str
    tamano_entrada: int
    cli_arg: str


@dataclass(slots=True)
class RunResult:
    tiempo_ms: int | float | None
    tiempo_us: int | float | None
    tiempo_ns: int | None
    exit_code: int
    output_value: str | None
    raw_stderr: str


def format_elapsed(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    mins, secs = divmod(seconds, 60)
    return f"{int(mins)}m {secs:04.1f}s"


def _get_sudo_ugid() -> tuple[int, int] | None:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return None
    sudo_uid = os.environ.get("SUDO_UID")
    sudo_gid = os.environ.get("SUDO_GID")
    if sudo_uid and sudo_gid:
        try:
            return int(sudo_uid), int(sudo_gid)
        except ValueError:
            pass
    return None


def restore_ownership(*paths: Path) -> None:
    ugid = _get_sudo_ugid()
    if ugid is None:
        return
    uid, gid = ugid
    for target in paths:
        if not target.exists():
            continue
        try:
            os.chown(target, uid, gid)
            if target.is_dir():
                for root, dirs, files in os.walk(target):
                    root_path = Path(root)
                    for name in (*dirs, *files):
                        os.chown(root_path / name, uid, gid)
        except OSError:
            pass


# ==============================================================================
# 1. LECTURA DE CONFIGURACIÓN (.cnf)
# ==============================================================================

def _strip_comment(line: str) -> str:
    in_quotes = False
    q_char = ""
    for i, ch in enumerate(line):
        if ch in ('"', "'"):
            if not in_quotes:
                in_quotes, q_char = True, ch
            elif ch == q_char:
                in_quotes = False
        elif not in_quotes and ch in ("#", ";"):
            return line[:i].strip()
    return line.strip()


def load_config(cnf_path: Path) -> ExperimentConfig:
    if not cnf_path.exists():
        raise FileNotFoundError(f"No existe el archivo de configuración: '{cnf_path}'")

    sections: dict[str, dict[str, str]] = {}
    current_sec: str | None = None

    with cnf_path.open("r", encoding="utf-8") as f:
        for line_num, raw_line in enumerate(f, start=1):
            line = _strip_comment(raw_line)
            if not line:
                continue
            if line.startswith("[") and line.endswith("]"):
                current_sec = line[1:-1].strip()
                sections.setdefault(current_sec, {})
                continue
            if current_sec is None or "=" not in line:
                raise ValueError(f"Sintaxis inválida en '{cnf_path}' (línea {line_num}): {line}")
            k, v = line.split("=", 1)
            sections[current_sec][k.strip().lower()] = v.strip()

    gen = sections.pop("general", {})
    if not sections:
        raise ValueError(f"No se encontró ninguna sección de algoritmo en '{cnf_path}'.")

    cat_name, cat_data = next(iter(sections.items()))
    pares_raw = cat_data.get("pares", "").split(",")[0].strip()
    if ":" not in pares_raw:
        raise ValueError(f"Formato inválido en 'pares' (esperado 'iter:rec'): {pares_raw}")
    prog_iter, prog_rec = [x.strip() for x in pares_raw.split(":", 1)]

    cfg = ExperimentConfig(
        bin_dir=Path(gen.get("bin_dir", "bin")),
        data_dir=Path(gen.get("data_dir", "random_generated_data")),
        output_csv=Path(gen.get("output_csv", "resultados_experimento.csv")),
        seed=int(gen.get("seed", 42)),
        cpu_core=int(gen.get("cpu_core", 2)),
        cpu_freq_ghz=float(gen.get("cpu_freq_ghz", 3.0)),
        categoria=cat_name,
        prog_iter=prog_iter,
        prog_rec=prog_rec,
        iteraciones=int(cat_data.get("iteraciones", 200)),
        min_size=int(cat_data.get("min_size", 1)),
        max_size=int(cat_data.get("max_size", 30000)),
        input_mode=cat_data.get("input_mode", "arg").strip(),
    )
    console.print(
        f"  [green]✔ Configuración cargada ('{cnf_path}'): [{cfg.categoria}] "
        f"{cfg.prog_iter} vs {cfg.prog_rec} (n={cfg.min_size}..{cfg.max_size}, seed={cfg.seed})[/]"
    )
    return cfg


# ==============================================================================
# 2. COMPILACIÓN MULTI-DISTRO (UBUNTU / ARCH) Y WRAPPER DE STACK 4 GiB
# ==============================================================================

def verify_system_tools(core_id: int) -> None:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        raise PermissionError(
            f"Se requieren permisos de root para fijar núcleo/frecuencia/SCHED_FIFO.\n"
            f"Ejecuta: sudo {' '.join(sys.argv)}"
        )

    for tool, pkg_hint in (
        ("taskset", "util-linux"),
        ("chrt", "util-linux"),
    ):
        if shutil.which(tool) is None:
            raise RuntimeError(f"Falta '{tool}' (instala el paquete '{pkg_hint}').")

    if shutil.which("g++") is None and shutil.which("clang++") is None:
        raise RuntimeError(
            "No se encontró compilador C++.\n"
            "  - Ubuntu/Debian: sudo apt install build-essential libgmp-dev\n"
            "  - Arch/CachyOS:  sudo pacman -S base-devel gmp"
        )

    avail_cores = sorted(os.sched_getaffinity(0))
    if core_id not in avail_cores:
        raise ValueError(f"El núcleo cpu_core={core_id} no existe en este sistema ({avail_cores}).")


def compile_binaries_and_wrapper(cfg: ExperimentConfig) -> Path:
    console.print("\n[bold blue]=== [1/3] Compilando proyecto (Makefile) y wrapper de stack (4 GiB) ===[/]")
    cfg.bin_dir.mkdir(parents=True, exist_ok=True)
    ugid = _get_sudo_ugid()
    user_kwargs: dict[str, int] = {"user": ugid[0], "group": ugid[1]} if ugid else {}

    # 1. Exigir y ejecutar exclusivamente el Makefile
    if not (Path("Makefile").is_file() or Path("makefile").is_file()):
        raise FileNotFoundError("No se encontró ningún 'Makefile' en el directorio actual.")

    if shutil.which("make") is None:
        raise RuntimeError(
            "No se encontró el comando 'make'.\n"
            "  - Ubuntu/Debian: sudo apt install build-essential\n"
            "  - Arch/CachyOS:  sudo pacman -S base-devel"
        )

    workers = os.cpu_count() or 1
    res = subprocess.run(["make", f"-j{workers}"], capture_output=True, text=True, **user_kwargs)
    if res.returncode != 0:
        raise RuntimeError(f"Error ejecutando 'make':\n{res.stdout}\n{res.stderr}")

    for prog in (cfg.prog_iter, cfg.prog_rec):
        bin_path = cfg.bin_dir / prog
        if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
            raise FileNotFoundError(
                f"El Makefile terminó sin generar el ejecutable '{bin_path}'."
            )

    # 2. Compilar _stack_wrapper.c (4 GiB RLIMIT_STACK)
    cc = shutil.which("gcc") or shutil.which("clang") or shutil.which("cc")
    if cc is None:
        raise RuntimeError("No se encontró compilador C (gcc/clang/cc) para el wrapper de stack.")

    wrap_c = cfg.bin_dir / "_stack_wrapper.c"
    wrap_bin = cfg.bin_dir / "_stack_wrapper"
    if not wrap_c.exists() or wrap_c.read_text(encoding="utf-8") != STACK_WRAPPER_C_CODE:
        wrap_c.write_text(STACK_WRAPPER_C_CODE, encoding="utf-8")
        if wrap_bin.exists():
            wrap_bin.unlink()

    if not wrap_bin.exists():
        subprocess.run([cc, "-O3", "-Wall", str(wrap_c), "-o", str(wrap_bin)], check=True, **user_kwargs)

    console.print(f"  [green]✔ Makefile compilado y wrapper de 4 GiB listo en '{cfg.bin_dir}/'.[/]")
    return wrap_bin

# ==============================================================================
# 3. AISLAMIENTO DE CPU, SMT Y FRECUENCIA (COMPATIBLE INTEL/AMD/VM)
# ==============================================================================

def get_smt_siblings(core_id: int) -> list[int]:
    sib_file = Path(f"/sys/devices/system/cpu/cpu{core_id}/topology/thread_siblings_list")
    if not sib_file.exists():
        return []
    cpus: list[int] = []
    for part in sib_file.read_text(encoding="utf-8").strip().split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            cpus.extend(range(int(a), int(b) + 1))
        elif part.strip():
            cpus.append(int(part))
    return [c for c in sorted(set(cpus)) if c != core_id]


@contextmanager
def isolate_hardware(core_id: int, freq_ghz: float):
    # 1. Fijar el controlador Python en otro núcleo distinto al de pruebas
    avail = sorted(os.sched_getaffinity(0))
    siblings = get_smt_siblings(core_id)
    forbidden = {core_id} | set(siblings)
    ctrl_candidates = [c for c in avail if c not in forbidden]
    if ctrl_candidates:
        ctrl_core = CONTROLLER_CORE if CONTROLLER_CORE in ctrl_candidates else ctrl_candidates[0]
        os.sched_setaffinity(0, {ctrl_core})
        console.print(
            f"[bold cyan]=== CPU: Controlador en núcleo [{ctrl_core}] | "
            f"Tests en núcleo [{core_id}] (SCHED_FIFO 99) ===[/]"
        )

    # 2. Apagar temporalmente hermanos SMT si el kernel lo permite
    disabled_smt: list[int] = []
    for sib in siblings:
        online_f = Path(f"/sys/devices/system/cpu/cpu{sib}/online")
        if online_f.exists() and online_f.read_text(encoding="utf-8").strip() == "1":
            try:
                online_f.write_text("0\n", encoding="utf-8")
                disabled_smt.append(sib)
            except OSError:
                pass
    if disabled_smt:
        console.print(f"[bold cyan]=== SMT: Hilos hermanos {disabled_smt} puestos OFFLINE ===[/]")

    # 3. Bloquear frecuencia si cpufreq está disponible
    cpufreq_dir = Path(f"/sys/devices/system/cpu/cpu{core_id}/cpufreq")
    min_f, max_f = cpufreq_dir / "scaling_min_freq", cpufreq_dir / "scaling_max_freq"
    gov_f = cpufreq_dir / "scaling_governor"
    avail_gov_f = cpufreq_dir / "scaling_available_governors"
    boost_f = Path("/sys/devices/system/cpu/cpufreq/boost")

    orig_min = orig_max = orig_gov = orig_boost = None
    freq_locked = False

    if freq_ghz > 0 and min_f.exists() and max_f.exists():
        try:
            orig_min = min_f.read_text(encoding="utf-8").strip()
            orig_max = max_f.read_text(encoding="utf-8").strip()
            orig_gov = gov_f.read_text(encoding="utf-8").strip() if gov_f.exists() else None
            orig_boost = boost_f.read_text(encoding="utf-8").strip() if boost_f.exists() else None

            if orig_boost == "1" and os.access(boost_f, os.W_OK):
                boost_f.write_text("0\n", encoding="utf-8")

            if orig_gov and avail_gov_f.exists() and os.access(gov_f, os.W_OK):
                avail_govs = avail_gov_f.read_text(encoding="utf-8").split()
                for g in ("userspace", "performance", "powersave"):
                    if g in avail_govs:
                        gov_f.write_text(f"{g}\n", encoding="utf-8")
                        break

            target_khz = int(round(freq_ghz * 1_000_000))
            avail_freq_f = cpufreq_dir / "scaling_available_frequencies"
            if avail_freq_f.exists():
                freqs = [int(x) for x in avail_freq_f.read_text(encoding="utf-8").split()]
                if freqs:
                    target_khz = min(freqs, key=lambda f: abs(f - target_khz))
            else:
                hw_min = int((cpufreq_dir / "cpuinfo_min_freq").read_text(encoding="utf-8").strip())
                hw_max = int((cpufreq_dir / "cpuinfo_max_freq").read_text(encoding="utf-8").strip())
                target_khz = max(hw_min, min(hw_max, target_khz))

            t_str = f"{target_khz}\n"
            if target_khz > int(orig_max):
                max_f.write_text(t_str, encoding="utf-8")
                min_f.write_text(t_str, encoding="utf-8")
            else:
                min_f.write_text(t_str, encoding="utf-8")
                max_f.write_text(t_str, encoding="utf-8")

            freq_locked = True
            console.print(f"[bold cyan]=== Frecuencia núcleo {core_id} fijada a {target_khz / 1_000_000:.2f} GHz ===[/]")
        except OSError as exc:
            console.print(f"[yellow][Aviso] No se pudo fijar frecuencia ({exc}); continuando sin bloqueo.[/]")
    else:
        console.print("[yellow][Aviso] cpufreq no disponible en este entorno; continuando.[/]")

    try:
        yield
    finally:
        if freq_locked and orig_min and orig_max:
            try:
                min_f.write_text(f"{orig_min}\n", encoding="utf-8")
                max_f.write_text(f"{orig_max}\n", encoding="utf-8")
                if orig_gov and gov_f.exists():
                    gov_f.write_text(f"{orig_gov}\n", encoding="utf-8")
                if orig_boost is not None and boost_f.exists():
                    boost_f.write_text(f"{orig_boost}\n", encoding="utf-8")
            except OSError:
                pass
        for sib in disabled_smt:
            try:
                Path(f"/sys/devices/system/cpu/cpu{sib}/online").write_text("1\n", encoding="utf-8")
            except OSError:
                pass


# ==============================================================================
# 4. EJECUCIÓN, PARSEO Y ORQUESTACIÓN DEL EXPERIMENTO
# ==============================================================================

TIMING_LINE_RE = re.compile(
    r"^(?:Tiempo en (?:milisegundos|microsegundos|nanosegundos):.*|TIME_MS=.*)$",
    re.MULTILINE,
)
RE_MS = re.compile(r"Tiempo en milisegundos:\s*([0-9]+(?:\.[0-9]+)?)")
RE_US = re.compile(r"Tiempo en microsegundos:\s*([0-9]+(?:\.[0-9]+)?)")
RE_NS = re.compile(r"Tiempo en nanosegundos:\s*([0-9]+)")


def parse_output(stdout: str) -> tuple[int | float | None, int | float | None, int | None, str]:
    m_ms, m_us, m_ns = RE_MS.search(stdout), RE_US.search(stdout), RE_NS.search(stdout)
    ms = (float(m_ms.group(1)) if "." in m_ms.group(1) else int(m_ms.group(1))) if m_ms else None
    us = (float(m_us.group(1)) if "." in m_us.group(1) else int(m_us.group(1))) if m_us else None
    ns = int(m_ns.group(1)) if m_ns else None

    if ms is None and ns is not None:
        ms = ns / 1_000_000.0
    if us is None and ns is not None:
        us = ns / 1_000.0
    if ns is None and us is not None:
        ns = int(round(us * 1_000))

    cleaned = TIMING_LINE_RE.sub("", stdout).strip()
    payload = cleaned.split(":", 1)[1] if ":" in cleaned else cleaned
    return ms, us, ns, " ".join(payload.split())


def summarize_output(value: str | None, max_len: int = 48) -> str:
    if value is None:
        return ""
    if value == "":
        return "<vacio>"
    if len(value) <= max_len:
        return value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    return f"sha256:{digest} (len={len(value)})"


def execute_task(
    bin_path: Path,
    cli_arg: str,
    core_id: int,
    wrapper_bin: Path,
    progress: Progress,
    active_task_id,
    label: str,
) -> RunResult:
    stop_event = threading.Event()
    t0 = time.perf_counter()

    def _ticker() -> None:
        while not stop_event.is_set():
            elapsed = format_elapsed(time.perf_counter() - t0)
            progress.update(active_task_id, description=f"[yellow]En curso:[/] {label} [bold white]({elapsed})[/]")
            stop_event.wait(0.1)

    th = threading.Thread(target=_ticker, daemon=True)
    th.start()

    cmd = ["taskset", "-c", str(core_id), "chrt", "-f", "99", str(wrapper_bin), str(bin_path), cli_arg]
    try:
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as out_f, \
             tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as err_f:
            proc = subprocess.Popen(cmd, stdout=out_f, stderr=err_f)
            rc = proc.wait()
            out_f.seek(0)
            err_f.seek(0)
            stdout, stderr = out_f.read(), err_f.read()
    except OSError as exc:
        return RunResult(None, None, None, -1, None, str(exc))
    finally:
        stop_event.set()
        th.join()

    if rc == 0:
        ms, us, ns, val = parse_output(stdout)
        return RunResult(ms, us, ns, rc, val, stderr)
    return RunResult(None, None, None, rc, None, stderr)


def run_experiment(cfg: ExperimentConfig, wrapper_bin: Path) -> None:
    rng = random.Random(cfg.seed)
    algo_name = cfg.prog_iter.replace("_iter2", "").replace("_iter", "")

    # Generar tamaños deterministas y barajar tareas
    sizes = [rng.randint(cfg.min_size, cfg.max_size) for _ in range(cfg.iteraciones)]
    tasks: list[ExecutionTask] = []

    if cfg.input_mode == "file":
        cfg.data_dir.mkdir(parents=True, exist_ok=True)

    for idx, n in enumerate(sizes, start=1):
        if cfg.input_mode == "arg":
            cli_arg = str(n)
        else:
            fpath = cfg.data_dir / f"{cfg.categoria}_seed{cfg.seed}_iter{idx:03d}_n{n}.txt"
            if not fpath.exists() or fpath.stat().st_size == 0:
                fpath.write_text(" ".join(str(rng.randint(0, 100_000_000)) for _ in range(n)) + "\n", encoding="utf-8")
            cli_arg = str(fpath)

        tasks.append(ExecutionTask(idx, algo_name, "iterativa", cfg.prog_iter, n, cli_arg))
        tasks.append(ExecutionTask(idx, algo_name, "recursiva", cfg.prog_rec, n, cli_arg))

    rng.shuffle(tasks)
    total_tasks = len(tasks)

    console.print(f"\n[bold blue]=== [2/3] Ejecutando {total_tasks} pruebas en orden aleatorio ===[/]")

    pair_results: dict[int, dict[str, RunResult]] = {}
    pair_status: dict[int, str] = {}
    mismatches: list[tuple[int, int, str, str]] = []
    rows: list[dict[str, object]] = []

    gc.collect()
    gc_enabled = gc.isenabled()
    gc.disable()

    try:
        with isolate_hardware(cfg.cpu_core, cfg.cpu_freq_ghz), \
             TwoLineProgress(
                 header_columns=(
                     SpinnerColumn(),
                     TextColumn("[progress.description]{task.description}", table_column=Column(no_wrap=False, overflow="fold")),
                 ),
                 bar_columns=(
                     BarColumn(bar_width=32),
                     MofNCompleteColumn(),
                     TaskProgressColumn(),
                     TimeElapsedColumn(),
                     TimeRemainingColumn(),
                 ),
                 console=console,
             ) as progress:
            overall = progress.add_task("[bold green]Progreso total", total=total_tasks)
            active = progress.add_task("[yellow]Iniciando...", total=None)

            for orden, task in enumerate(tasks, start=1):
                label = f"{task.prog_name} (id={task.id_entrada:03d}, n={task.tamano_entrada})"
                res = execute_task(
                    cfg.bin_dir / task.prog_name,
                    task.cli_arg,
                    cfg.cpu_core,
                    wrapper_bin,
                    progress,
                    active,
                    label,
                )

                bucket = pair_results.setdefault(task.id_entrada, {})
                bucket[task.implementacion] = res

                tag = ""
                if "iterativa" in bucket and "recursiva" in bucket:
                    r_it, r_rec = bucket["iterativa"], bucket["recursiva"]
                    if r_it.exit_code != 0 or r_rec.exit_code != 0 or r_it.output_value is None or r_rec.output_value is None:
                        st = "ERROR"
                        tag = " | Coinciden: [red]ERROR[/]"
                    elif r_it.output_value == r_rec.output_value:
                        st = "SI"
                        tag = " | Coinciden: [green]SI[/]"
                    else:
                        st = "NO"
                        tag = " | Coinciden: [bold red]NO[/]"
                        mismatches.append((
                            task.id_entrada,
                            task.tamano_entrada,
                            summarize_output(r_it.output_value, 60),
                            summarize_output(r_rec.output_value, 60),
                        ))
                    pair_status[task.id_entrada] = st
                    del pair_results[task.id_entrada]

                rows.append({
                    "orden_global": orden,
                    "categoria": cfg.categoria,
                    "id_entrada": task.id_entrada,
                    "algoritmo": task.algoritmo,
                    "implementacion": task.implementacion,
                    "tamano_entrada": task.tamano_entrada,
                    "tiempo_ms": res.tiempo_ms if res.tiempo_ms is not None else "",
                    "tiempo_us": res.tiempo_us if res.tiempo_us is not None else "",
                    "tiempo_ns": res.tiempo_ns if res.tiempo_ns is not None else "",
                    "exit_code": res.exit_code,
                    "resultado_resumen": summarize_output(res.output_value),
                    "coinciden": "",
                })

                rc_color = "green" if res.exit_code == 0 else "bold red"
                progress.console.print(
                    f"  [[dim]{orden:04d}/{total_tasks:04d}[/]] [bold]{task.prog_name:<14}[/] "
                    f"(id={task.id_entrada:03d}, n={task.tamano_entrada:<6}) | "
                    f"{res.tiempo_us if res.tiempo_us is not None else 'ERR'} us | "
                    f"rc=[{rc_color}]{res.exit_code}[/]{tag}"
                )
                if res.exit_code != 0 and res.raw_stderr.strip():
                    progress.console.print(f"      [red]stderr: {res.raw_stderr.strip()}[/]")

                progress.advance(overall)

            progress.update(active, description="[green]Pruebas finalizadas", completed=1, total=1)
    finally:
        if gc_enabled:
            gc.enable()
        gc.collect()

    # Escribir CSV final con el estado de coincidencia resuelto
    fieldnames = [
        "orden_global", "categoria", "id_entrada", "algoritmo", "implementacion",
        "tamano_entrada", "tiempo_ms", "tiempo_us", "tiempo_ns",
        "exit_code", "resultado_resumen", "coinciden",
    ]
    with cfg.output_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            row["coinciden"] = pair_status.get(int(row["id_entrada"]), "PENDIENTE")  # type: ignore[arg-type]
            writer.writerow(row)

    iguales = sum(1 for s in pair_status.values() if s == "SI")
    distintos = sum(1 for s in pair_status.values() if s == "NO")
    errores = sum(1 for s in pair_status.values() if s == "ERROR")

    console.print("\n[bold blue]=== [3/3] Resumen de verificación ===[/]")
    console.print(f"  Pares comparados : {len(pair_status)}")
    console.print(f"  Coinciden (SI)   : [green]{iguales}[/]")
    console.print(f"  Difieren  (NO)   : [red]{distintos}[/]")
    console.print(f"  Con error (ERROR): [yellow]{errores}[/]")

    if mismatches:
        console.print("\n  [bold red][!] Discrepancias:[/]")
        for eid, n, s_it, s_rec in mismatches[:10]:
            console.print(f"    - id={eid:03d} (n={n}): iter='{s_it}' != rec='{s_rec}'")

    console.print(f"\n[bold green]=== CSV guardado en: {cfg.output_csv} ===[/]")


def main() -> None:
    cnf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("algoritmos.cnf")
    cfg: ExperimentConfig | None = None
    try:
        cfg = load_config(cnf_path)
        verify_system_tools(cfg.cpu_core)
        wrapper_bin = compile_binaries_and_wrapper(cfg)
        run_experiment(cfg, wrapper_bin)
    except Exception as exc:
        console.print(f"[bold red][Error][/] {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        if cfg is not None:
            restore_ownership(cfg.bin_dir, cfg.data_dir, cfg.output_csv)


if __name__ == "__main__":
    main()