// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The "Комп'ютер" card of the desktop widgets: how busy the processor,
// memory, disk, network, graphics, NPU and battery are. Logic without GNOME,
// so that node can test it. Everything is read from /proc and /sys, no
// program is run, no root is needed, nothing leaves the computer. A value
// the computer does not give is null, never 0: the card then says
// "unavailable" rather than draw a flat line (Intel graphics give no load
// without extra rights, so only the clock speed is shown).
//
// env is the one thing that touches the system:
//   read(path)  -> text, or null
//   list(path)  -> names in a directory, or []
//   fsInfo(path) -> {size, free} in bytes, or null
// Not read, not shown: serial numbers, MAC and IP addresses, network names,
// process names (the same rule as mcp/hardware).

export const INDICATORS = ['cpu', 'mem', 'disk', 'net', 'gpu', 'npu', 'battery', 'temp'];
export const HISTORY_LENGTH = 60;

// The same limits as mcp/hardware/sysinfo.py (health()), so that the card and
// Gloxi agree on what is wrong.
export const LIMITS = {
    diskFreeFraction: 0.10,
    diskFreeBytes: 5 * 1024 ** 3,
    memoryAvailableFraction: 0.10,
    memoryWaitingPercent: 10,
    swapUsedFraction: 0.5,
    batteryHealthPercent: 70,
    batteryLowPercent: 15,
    // "Too hot" is either very close to the critical temperature that the
    // processor itself reports, for a short while, or clearly warm for a long
    // while. A short jump under load is normal and says nothing; heat that
    // stays is worth showing, also when the processor looks idle (the built-in
    // graphics heats the same chip). below: degrees under the critical limit
    // (95 and 85 °C for a limit of 100).
    temperatureRules: [{below: 5, holdMs: 30_000}, {below: 15, holdMs: 180_000}],
    // The limit assumed when the sensor gives no believable one.
    temperatureCriticalC: 100,
    // Once shown it stays until the reading drops this far below the rule's
    // temperature, so the warning does not blink.
    temperatureClearGapC: 5,
};

// The full monitors the title of the card can open, the first one installed
// wins. Vilna does not ship one yet; whichever the person has is used.
export const MONITOR_APPS = [
    'net.nokyan.Resources.desktop', 'io.missioncenter.MissionCenter.desktop', 'org.gnome.SystemMonitor.desktop', 'gnome-system-monitor.desktop',
];

export const pickMonitor = (isInstalled, apps = MONITOR_APPS) => apps.find(id => isInstalled(id)) ?? null;

const num = text => {
    const v = Number.parseInt(String(text ?? '').trim(), 10);
    return Number.isFinite(v) ? v : null;
};

export function parseCpuStat(text) {
    const lines = String(text ?? '').split('\n');
    const first = lines.find(l => /^cpu\s/.test(l));
    if (!first)
        return null;
    const f = first.trim().split(/\s+/).slice(1).map(Number);
    if (f.length < 4 || f.some(Number.isNaN))
        return null;
    // idle + iowait count as idle; guest time is already inside user/nice.
    const idle = f[3] + (f[4] ?? 0);
    const total = f.slice(0, 8).reduce((a, b) => a + b, 0);
    return {total, idle, cores: lines.filter(l => /^cpu\d+\s/.test(l)).length};
}

export function cpuPercent(prev, cur) {
    if (!prev || !cur)
        return null;
    const total = cur.total - prev.total;
    if (total <= 0)
        return null;
    return Math.min(100, Math.max(0, Math.round(100 * (1 - (cur.idle - prev.idle) / total))));
}

export function parseMeminfo(text) {
    const out = {};
    for (const line of String(text ?? '').split('\n')) {
        const m = line.match(/^(\w+):\s+(\d+)/);
        if (m)
            out[m[1]] = Number(m[2]) * 1024;
    }
    if (!out.MemTotal)
        return null;
    const available = out.MemAvailable ?? out.MemFree ?? 0;
    const swapTotal = out.SwapTotal ?? 0;
    return {
        total: out.MemTotal,
        available,
        used: Math.max(0, out.MemTotal - available),
        swapTotal,
        swapUsed: Math.max(0, swapTotal - (out.SwapFree ?? swapTotal)),
    };
}

// "some avg10=1.23 ..." from /proc/pressure/memory: the share of the last 10
// seconds in which something waited for memory. null where the kernel has no
// pressure files.
export function parsePressure(text) {
    const m = String(text ?? '').match(/^some .*avg10=([0-9.]+)/m);
    return m ? Number(m[1]) : null;
}

// Virtual and tunnel interfaces repeat the traffic of a real one.
const VIRTUAL_NET = /^(lo|veth|docker|br-|virbr|vnet|tun|tap|wg|tailscale|vboxnet|zt|ifb|dummy)/;

export function parseNetDev(text) {
    let rx = 0;
    let tx = 0;
    let seen = false;
    for (const line of String(text ?? '').split('\n')) {
        const m = line.match(/^\s*([^:\s]+):\s*(.*)$/);
        if (!m || VIRTUAL_NET.test(m[1]))
            continue;
        const f = m[2].trim().split(/\s+/).map(Number);
        if (f.length < 9 || f.some(Number.isNaN))
            continue;
        rx += f[0];
        tx += f[8];
        seen = true;
    }
    return seen ? {rx, tx} : null;
}

// Whole disks only: a partition would count its bytes twice.
const WHOLE_DISK = /^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+)$/;

export function parseDiskstats(text) {
    let read = 0;
    let write = 0;
    let seen = false;
    for (const line of String(text ?? '').split('\n')) {
        const f = line.trim().split(/\s+/);
        if (f.length < 10 || !WHOLE_DISK.test(f[2]))
            continue;
        // Fields 6 and 10: sectors read and written (always 512 bytes).
        read += Number(f[5]) * 512;
        write += Number(f[9]) * 512;
        seen = true;
    }
    return seen ? {read, write} : null;
}

const rate = (prev, cur, seconds) =>
    prev === null || cur === null || seconds <= 0 || cur < prev ? null : Math.round((cur - prev) / seconds);

// The package temperature of the processor, in degrees, or null.
const CPU_SENSORS = new Set(['coretemp', 'k10temp', 'zenpower', 'cpu_thermal', 'x86_pkg_temp']);

const STATIC_DIRS = new Set(['/sys/devices/system/cpu', '/sys/class/hwmon', '/sys/class/drm', '/sys/class/accel']);

// The temperature from which a rule counts, for a processor with this critical
// limit (null when the sensor gives none). Values outside 70–125 °C are not a
// processor limit and are ignored.
export function hotFrom(criticalC, rule, limits = LIMITS) {
    return (criticalC >= 70 && criticalC <= 125 ? criticalC : limits.temperatureCriticalC) - rule.below;
}

// A longer pause between two readings (suspend) starts the wait again.
const HEAT_GAP_MS = 10_000;

// Says whether the processor has been too hot for long enough to warn.
export class HeatWatch {
    constructor(limits = LIMITS) {
        this._limits = limits;
        this.reset();
    }

    reset() {
        this._states = this._limits.temperatureRules.map(rule => ({rule, since: null, hot: false}));
        this._last = null;
    }

    update(celsius, criticalC, nowMs) {
        if (this._last !== null && nowMs - this._last > HEAT_GAP_MS)
            this.reset();
        this._last = nowMs;
        for (const s of this._states) {
            const from = hotFrom(criticalC, s.rule, this._limits);
            if (celsius === null || celsius < from - (s.hot ? this._limits.temperatureClearGapC : 0)) {
                s.since = null;
                s.hot = false;
            } else {
                s.since ??= nowMs;
                s.hot ||= nowMs - s.since >= s.rule.holdMs;
            }
        }
        return this._states.some(s => s.hot);
    }
}

export class History {
    constructor(length = HISTORY_LENGTH) {
        this.length = length;
        this.values = [];
    }

    push(v) {
        this.values.push(v);
        if (this.values.length > this.length)
            this.values.shift();
    }

    clear() {
        this.values = [];
    }
}

export class HwSampler {
    constructor(env, enabled = INDICATORS) {
        this._enabled = new Set(enabled);
        this._prev = {};
        this._prevAt = null;
        this._lists = new Map();
        this._heat = new HeatWatch();
        // Directories that do not change while the computer runs are listed
        // once (processor cores, sensors, graphics cards, NPUs).
        const list = env.list;
        this._env = {...env, list: path => {
            if (!STATIC_DIRS.has(path))
                return list(path);
            if (!this._lists.has(path))
                this._lists.set(path, list(path));
            return this._lists.get(path);
        }};
    }

    // The indicators the person turned off are not read at all.
    setEnabled(ids) {
        this._enabled = new Set(ids);
        this._prev = {};
        this._prevAt = null;
        this._heat.reset();
    }

    // Forget the last reading, so that the first one after a pause (panel
    // hidden, screen locked) does not show an average over the pause.
    reset() {
        this._prev = {};
        this._prevAt = null;
        this._heat.reset();
    }

    sample(nowMs) {
        const on = id => this._enabled.has(id);
        const seconds = this._prevAt === null ? 0 : (nowMs - this._prevAt) / 1000;
        const env = this._env;
        const out = {};
        const prev = this._prev;
        const cur = {};

        if (on('cpu')) {
            cur.cpu = parseCpuStat(env.read('/proc/stat'));
            out.cpu = {percent: cpuPercent(prev.cpu, cur.cpu), cores: cur.cpu?.cores ?? null, freqMhz: this._cpuFreq()};
        }
        if (on('temp')) {
            const {celsius, critical} = this._cpuTemperature();
            out.temp = {celsius, hot: this._heat.update(celsius, critical, nowMs)};
        }
        if (on('mem')) {
            const mem = parseMeminfo(env.read('/proc/meminfo'));
            out.mem = mem && {...mem, waitingPercent: parsePressure(env.read('/proc/pressure/memory'))};
        }
        if (on('disk')) {
            const fs = env.fsInfo('/');
            cur.disk = parseDiskstats(env.read('/proc/diskstats'));
            out.disk = {
                total: fs?.size ?? null,
                free: fs ? fs.free : null,
                used: fs ? fs.size - fs.free : null,
                readBps: rate(prev.disk?.read ?? null, cur.disk?.read ?? null, seconds),
                writeBps: rate(prev.disk?.write ?? null, cur.disk?.write ?? null, seconds),
            };
        }
        if (on('net')) {
            cur.net = parseNetDev(env.read('/proc/net/dev'));
            out.net = {
                rxBps: rate(prev.net?.rx ?? null, cur.net?.rx ?? null, seconds),
                txBps: rate(prev.net?.tx ?? null, cur.net?.tx ?? null, seconds),
                present: cur.net !== null,
            };
        }
        if (on('gpu'))
            out.gpu = this._gpu();
        if (on('npu')) {
            const npu = this._npu();
            cur.npuBusy = npu?.busyUs ?? null;
            out.npu = npu && {
                kind: npu.kind,
                percent: seconds > 0 && prev.npuBusy != null && cur.npuBusy != null && cur.npuBusy >= prev.npuBusy
                    ? Math.min(100, Math.round(100 * (cur.npuBusy - prev.npuBusy) / (seconds * 1e6))) : null,
                memoryBytes: npu.memoryBytes,
            };
        }
        if (on('battery'))
            out.battery = this._battery();

        this._prev = cur;
        this._prevAt = nowMs;
        return out;
    }

    _cpuFreq() {
        const env = this._env;
        const freqs = env.list('/sys/devices/system/cpu')
            .filter(n => /^cpu\d+$/.test(n))
            .map(n => num(env.read(`/sys/devices/system/cpu/${n}/cpufreq/scaling_cur_freq`)))
            .filter(v => v !== null);
        return freqs.length ? Math.round(freqs.reduce((a, b) => a + b, 0) / freqs.length / 1000) : null;
    }

    _cpuTemperature() {
        const env = this._env;
        for (const n of env.list('/sys/class/hwmon')) {
            const name = (env.read(`/sys/class/hwmon/${n}/name`) ?? '').trim();
            if (!CPU_SENSORS.has(name))
                continue;
            const milli = num(env.read(`/sys/class/hwmon/${n}/temp1_input`));
            if (milli === null)
                continue;
            const crit = num(env.read(`/sys/class/hwmon/${n}/temp1_crit`));
            return {celsius: Math.round(milli / 1000), critical: crit === null ? null : Math.round(crit / 1000)};
        }
        return {celsius: null, critical: null};
    }

    // Graphics. kind: amd | intel | nvidia | other. percent is null where the
    // kernel gives no load without extra rights (Intel) or at all (Mesa on
    // NVIDIA); then only the clock speed, or just "present", is shown.
    _gpu() {
        const env = this._env;
        const cards = env.list('/sys/class/drm').filter(n => /^card\d+$/.test(n));
        let found = null;
        for (const n of cards) {
            const dev = `/sys/class/drm/${n}/device`;
            const vendor = (env.read(`${dev}/vendor`) ?? '').trim().toLowerCase();
            const kind = vendor === '0x1002' ? 'amd' : vendor === '0x8086' ? 'intel' : vendor === '0x10de' ? 'nvidia' : 'other';
            let gpu = {kind, percent: null, freqMhz: null};
            if (kind === 'amd') {
                gpu.percent = num(env.read(`${dev}/gpu_busy_percent`));
                for (const h of env.list(`${dev}/hwmon`)) {
                    const hz = num(env.read(`${dev}/hwmon/${h}/freq1_input`));
                    if (hz !== null) {
                        gpu.freqMhz = Math.round(hz / 1e6);
                        break;
                    }
                }
            } else if (kind === 'intel') {
                gpu.freqMhz = num(env.read(`/sys/class/drm/${n}/gt_cur_freq_mhz`))
                    ?? num(env.read(`/sys/class/drm/${n}/gt/gt0/rps_cur_freq_mhz`))
                    ?? num(env.read(`${dev}/tile0/gt0/freq0/cur_freq`));
            }
            // A discrete card beats an integrated one, and one that reports a
            // load beats one that does not.
            if (!found || (gpu.percent !== null && found.percent === null))
                found = gpu;
        }
        return found;
    }

    // NPU: /sys/class/accel/accelN. Intel (intel_vpu, kernel 6.11+) counts the
    // microseconds it was busy; AMD (amdxdna) has no such counter that we know
    // of, so it is only "present".
    _npu() {
        const env = this._env;
        for (const n of env.list('/sys/class/accel').filter(x => /^accel\d+$/.test(x))) {
            const dev = `/sys/class/accel/${n}/device`;
            const driver = (env.read(`${dev}/uevent`) ?? '').match(/^DRIVER=(.+)$/m)?.[1];
            if (driver === 'intel_vpu') {
                return {
                    kind: 'intel', busyUs: num(env.read(`${dev}/npu_busy_time_us`)),
                    memoryBytes: num(env.read(`${dev}/npu_memory_utilization`)),
                };
            }
            if (driver === 'amdxdna')
                return {kind: 'amd', busyUs: null, memoryBytes: null};
            return {kind: 'other', busyUs: null, memoryBytes: null};
        }
        return null;
    }

    _battery() {
        const env = this._env;
        const base = '/sys/class/power_supply';
        for (const n of env.list(base).filter(x => x.startsWith('BAT')).sort()) {
            const d = `${base}/${n}`;
            const full = num(env.read(`${d}/energy_full`)) ?? num(env.read(`${d}/charge_full`));
            const design = num(env.read(`${d}/energy_full_design`)) ?? num(env.read(`${d}/charge_full_design`));
            return {
                percent: num(env.read(`${d}/capacity`)),
                status: (env.read(`${d}/status`) ?? 'unknown').trim().toLowerCase(),
                healthPercent: full && design ? Math.min(100, Math.round(100 * full / design)) : null,
            };
        }
        return null;
    }
}

// What is wrong, in the order it is worth showing. Each item is {id, kind,
// level: 'warn'}; the card turns it into words (15 languages) and a mark, so
// that colour is never the only signal. Only the indicators that are on count.
export function attention(sample, limits = LIMITS) {
    const out = [];
    const {disk, mem, battery, temp} = sample;
    if (disk?.total && disk.free !== null) {
        if (disk.free < limits.diskFreeBytes || disk.free / disk.total < limits.diskFreeFraction)
            out.push({id: 'disk', kind: 'disk_almost_full', level: 'warn'});
    }
    if (mem?.total) {
        if (mem.available / mem.total < limits.memoryAvailableFraction)
            out.push({id: 'mem', kind: 'memory_low', level: 'warn'});
        else if ((mem.waitingPercent ?? 0) >= limits.memoryWaitingPercent)
            out.push({id: 'mem', kind: 'slow_for_memory', level: 'warn'});
        if (mem.swapTotal && mem.swapUsed > mem.swapTotal * limits.swapUsedFraction)
            out.push({id: 'mem', kind: 'swap_busy', level: 'warn'});
    }
    if (battery) {
        if (battery.healthPercent !== null && battery.healthPercent < limits.batteryHealthPercent)
            out.push({id: 'battery', kind: 'battery_worn', level: 'warn'});
        if (battery.percent !== null && battery.percent < limits.batteryLowPercent && battery.status === 'discharging')
            out.push({id: 'battery', kind: 'battery_low', level: 'warn'});
    }
    if (temp?.hot)
        out.push({id: 'temp', kind: 'too_hot', level: 'warn'});
    return out;
}
