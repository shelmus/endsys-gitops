#!/usr/bin/env python3
"""Generate the "Hosts" and "Kubernetes Resources" Grafana dashboards.

Writes two ConfigMaps (label grafana_dashboard: "1") next to the other
dashboards in kube-prometheus-stack. Edit this file, rerun it, commit both.

    python3 scripts/grafana/gen_hosts_k8s_dashboards.py

Metric notes (checked against live Prometheus, 2026-12-17):
- Hosts come from every node_exporter job (kube1-3 via `node-exporter`,
  Lyris via `gameserver`); the host picker reads node_uname_info, so a new
  scraped host shows up without editing this file.
- Longhorn iSCSI attachments appear as `VIRTUAL-DISK` block devices on the
  Talos nodes; disk I/O panels keep only physical disks via node_disk_info.
- Lyris's ZFS ARC counts as "used" memory; it is reclaimable cache, so it is
  drawn as its own series.
- The cluster has no kube-prometheus recording rules (defaultRules off), so
  the Kubernetes panels use raw cAdvisor / kube-state-metrics series.
"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "kubernetes/apps/kube-prometheus-stack/kube-prometheus-stack/app"
DS = {"type": "prometheus", "uid": "$datasource"}

# Physical NICs / filesystems / disks.
NIC = 'device=~"en.*|eth.*|wl.*"'
# Local filesystems only: network mounts (yggdrasil mounts Lyris's vault over NFS) would count a disk twice.
FS = 'fstype!~"tmpfs|overlay|squashfs|ramfs|nsfs|fuse.*|rootfs|vfat|devtmpfs|autofs|nfs.*|cifs|smb.*"'
PHYS_DISK = '* on (instance, device) group_left (model) node_disk_info{model!="VIRTUAL-DISK"}'
NAME = "* on (instance) group_left (nodename) node_uname_info"
RUNNING = '* on (namespace, pod) group_left () (kube_pod_status_phase{phase=~"Pending|Running"} == 1)'
CTR = 'container!="", container!="POD", image!=""'


class Board:
    def __init__(self):
        self.panels, self.y, self.x, self.rowh, self.nid = [], 0, 0, 0, 1

    def _id(self):
        self.nid += 1
        return self.nid

    def row(self, title, repeat=None, collapsed=False):
        self._newline()
        p = {"id": self._id(), "type": "row", "title": title, "collapsed": collapsed,
             "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}, "panels": []}
        if repeat:
            p["repeat"] = repeat
        self.panels.append(p)
        self.y += 1

    def _newline(self):
        if self.x:
            self.y += self.rowh
            self.x, self.rowh = 0, 0

    def add(self, panel, w, h):
        if self.x + w > 24:
            self._newline()
        panel["id"] = self._id()
        panel["gridPos"] = {"h": h, "w": w, "x": self.x, "y": self.y}
        self.panels.append(panel)
        self.x += w
        self.rowh = max(self.rowh, h)
        return panel


def tgt(expr, legend="__auto", ref="A", instant=False, fmt=None):
    t = {"datasource": DS, "refId": ref, "expr": expr, "legendFormat": legend}
    if instant:
        t.update(instant=True, range=False)
    if fmt:
        t["format"] = fmt
    return t


def thresholds(*steps):
    s = [{"color": steps[0], "value": None}]
    for v, c in zip(steps[1::2], steps[2::2]):
        s.append({"color": c, "value": v})
    return {"mode": "absolute", "steps": s}


PCT_T = thresholds("green", 70, "orange", 90, "red")
OVER_REQ_T = thresholds("green", 100, "orange", 200, "red")  # usage vs request: >100% = using more than reserved


def stat(title, expr, unit="none", desc="", th=None, decimals=None, legend="__auto",
         color="background", graph="none"):
    d = {"unit": unit, "thresholds": th or thresholds("blue"), "mappings": []}
    if decimals is not None:
        d["decimals"] = decimals
    return {"type": "stat", "title": title, "description": desc, "datasource": DS,
            "targets": [tgt(expr, legend, instant=graph == "none")],
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"colorMode": color, "graphMode": graph, "justifyMode": "center",
                        "textMode": "auto", "wideLayout": True,
                        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}


def ts(title, targets, unit="none", desc="", stack=False, fill=10, minv=None, maxv=None,
       overrides=None, legend_calcs=("mean", "max")):
    d = {"unit": unit, "custom": {"fillOpacity": fill, "lineWidth": 1, "showPoints": "never",
                                  "stacking": {"mode": "normal" if stack else "none"}}}
    if minv is not None:
        d["min"] = minv
    if maxv is not None:
        d["max"] = maxv
    overrides = list(overrides or [])
    if "below" in title:  # second query (out/write) is drawn under the axis; legend stays positive
        overrides.append({"matcher": {"id": "byFrameRefID", "options": "B"},
                          "properties": [{"id": "custom.transform", "value": "negative-Y"}]})
    return {"type": "timeseries", "title": title, "description": desc, "datasource": DS,
            "targets": targets, "fieldConfig": {"defaults": d, "overrides": overrides},
            "options": {"legend": {"displayMode": "table", "placement": "bottom",
                                   "calcs": list(legend_calcs), "sortBy": "Max", "sortDesc": True},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def bargauge(title, expr, unit="percent", legend="__auto", desc="", th=None, maxv=100, minv=0):
    d = {"unit": unit, "min": minv, "thresholds": th or PCT_T}
    if legend != "__auto":  # a lone series would otherwise lose its name
        d["displayName"] = legend.replace("{{", "${__field.labels.").replace("}}", "}")
    if maxv is not None:
        d["max"] = maxv
    return {"type": "bargauge", "title": title, "description": desc, "datasource": DS,
            "targets": [tgt(expr, legend, instant=True)],
            "fieldConfig": {"defaults": d, "overrides": []},
            "options": {"displayMode": "gradient", "orientation": "horizontal", "showUnfilled": True,
                        "valueMode": "color", "namePlacement": "left", "sizing": "manual",
                        "minVizHeight": 14, "maxVizHeight": 22,
                        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}


def table(title, cols, key, desc="", sort=None, extra_overrides=None):
    """cols: list of (header, expr, unit). Instant table queries merged on `key` labels."""
    targets, rename, overrides = [], {}, []
    for i, col in enumerate(cols):
        hdr, expr, unit = col[:3]
        th = col[3] if len(col) > 3 else PCT_T
        ref = chr(ord("A") + i)
        targets.append(tgt(expr, ref=ref, instant=True, fmt="table"))
        rename["Value" if len(cols) == 1 else f"Value #{ref}"] = hdr
        o = {"matcher": {"id": "byName", "options": hdr}, "properties": [{"id": "unit", "value": unit}]}
        if unit == "percent":
            o["properties"] += [{"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "gradient"}},
                                {"id": "thresholds", "value": th}, {"id": "decimals", "value": 0}]
        overrides.append(o)
    keep = {k: True for k in key} | {c[0]: True for c in cols}
    exclude = {"Time": True}
    return {"type": "table", "title": title, "description": desc, "datasource": DS, "targets": targets,
            "transformations": [
                {"id": "merge", "options": {}},
                {"id": "organize", "options": {"renameByName": rename, "excludeByName": exclude,
                                               "indexByName": {n: i for i, n in enumerate(list(key) + list(rename.values()))}}},
                {"id": "filterFieldsByName", "options": {"include": {"names": list(keep)}}},
            ],
            "fieldConfig": {"defaults": {"custom": {"align": "auto", "filterable": False, "minWidth": 60}},
                            "overrides": overrides + (extra_overrides or [])},
            "options": {"showHeader": True, "cellHeight": "sm",
                        "sortBy": [{"displayName": sort or cols[0][0], "desc": True}]}}


def dashboard(title, uid, tags, panels, templating, desc, refresh="1m", time_from="now-6h"):
    return {"annotations": {"list": []}, "description": desc, "editable": False,
            "fiscalYearStartMonth": 0, "graphTooltip": 1, "links": [], "panels": panels,
            "refresh": refresh, "schemaVersion": 39, "tags": tags,
            "templating": {"list": templating}, "time": {"from": time_from, "to": "now"},
            "timepicker": {}, "timezone": "browser", "title": title, "uid": uid, "version": 1}


DS_VAR = {"name": "datasource", "label": "Data source", "type": "datasource", "query": "prometheus",
          "current": {"selected": True, "text": "default", "value": "default"}, "hide": 0}


def query_var(name, label, query, regex="", multi=True, include_all=True, all_value=None):
    v = {"name": name, "label": label, "type": "query", "datasource": DS,
         "query": {"query": query, "refId": "var"}, "definition": query, "regex": regex,
         "refresh": 2, "sort": 1, "multi": multi, "includeAll": include_all,
         "current": {"selected": True, "text": ["All"], "value": ["$__all"]} if include_all else {},
         "hide": 0, "options": []}
    if all_value:
        v["allValue"] = all_value
    return v


# --------------------------------------------------------------------------- hosts
def hosts():
    b = Board()
    H = 'instance=~"$host"'
    b.row("All hosts")
    b.add(table("Host summary", [
        ("Uptime", f"(time() - node_boot_time_seconds{{{H}}}) {NAME}", "s"),
        ("CPUs", f"count by (instance) (node_cpu_seconds_total{{{H}, mode=\"idle\"}}) {NAME}", "none"),
        ("CPU %", f"(100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{{H}, mode=\"idle\"}}[5m])))) {NAME}", "percent"),
        ("RAM", f"node_memory_MemTotal_bytes{{{H}}} {NAME}", "bytes"),
        ("RAM %", f"(100 * (1 - node_memory_MemAvailable_bytes{{{H}}} / node_memory_MemTotal_bytes{{{H}}})) {NAME}", "percent"),
        ("Disk %", f"max by (instance) (100 * (1 - node_filesystem_avail_bytes{{{H}, {FS}}} / node_filesystem_size_bytes{{{H}, {FS}}})) {NAME}", "percent"),
        ("Load/CPU", f"(node_load1{{{H}}} / on (instance) count by (instance) (node_cpu_seconds_total{{{H}, mode=\"idle\"}})) {NAME}", "percentunit"),
        ("Net in", f"sum by (instance) (rate(node_network_receive_bytes_total{{{H}, {NIC}}}[5m]) * 8) {NAME}", "bps"),
        ("Net out", f"sum by (instance) (rate(node_network_transmit_bytes_total{{{H}, {NIC}}}[5m]) * 8) {NAME}", "bps"),
        ("Max temp", f"max by (instance) (node_hwmon_temp_celsius{{{H}}}) {NAME}", "celsius"),
    ], key=["nodename"], sort="CPU %",
        desc="One line per scraped host. RAM % counts ZFS cache (Lyris) as used; see the host's memory panel."), 24, 7)
    b.add(ts("CPU used", [tgt(f"(100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{{H}, mode=\"idle\"}}[$__rate_interval])))) {NAME}", "{{nodename}}")],
             "percent", minv=0, maxv=100, fill=0), 12, 8)
    b.add(ts("Memory used", [tgt(f"(100 * (1 - node_memory_MemAvailable_bytes{{{H}}} / node_memory_MemTotal_bytes{{{H}}})) {NAME}", "{{nodename}}")],
             "percent", minv=0, maxv=100, fill=0), 12, 8)
    b.add(ts("Network traffic (physical NICs; in above, out below)", [
        tgt(f"sum by (nodename) (rate(node_network_receive_bytes_total{{{H}, {NIC}}}[$__rate_interval]) * 8 {NAME})", "{{nodename}} in", "A"),
        tgt(f"sum by (nodename) (rate(node_network_transmit_bytes_total{{{H}, {NIC}}}[$__rate_interval]) * 8 {NAME})", "{{nodename}} out", "B"),
    ], "bps", fill=0), 12, 8)
    b.add(ts("Disk throughput (physical disks; read above, write below)", [
        tgt(f"sum by (nodename) ((rate(node_disk_read_bytes_total{{{H}}}[$__rate_interval]) {PHYS_DISK}) {NAME})", "{{nodename}} read", "A"),
        tgt(f"sum by (nodename) ((rate(node_disk_written_bytes_total{{{H}}}[$__rate_interval]) {PHYS_DISK}) {NAME})", "{{nodename}} write", "B"),
    ], "Bps", fill=0, desc="Longhorn's iSCSI volumes (VIRTUAL-DISK) are excluded; their I/O lands on the node's NVMe."), 12, 8)

    # Per-host detail, repeated for every selected host.
    b.row("$host", repeat="host")
    b.add(stat("Uptime", f"time() - node_boot_time_seconds{{{H}}}", "s", decimals=1), 3, 4)
    b.add(stat("CPU", f"100 * (1 - avg(rate(node_cpu_seconds_total{{{H}, mode=\"idle\"}}[5m])))", "percent", th=PCT_T, decimals=0, graph="area"), 3, 4)
    b.add(stat("RAM", f"100 * (1 - node_memory_MemAvailable_bytes{{{H}}} / node_memory_MemTotal_bytes{{{H}}})", "percent", th=PCT_T, decimals=0, graph="area",
               desc="Includes ZFS ARC on ZFS hosts (reclaimable)."), 3, 4)
    b.add(stat("Swap", f"100 * (1 - node_memory_SwapFree_bytes{{{H}}} / (node_memory_SwapTotal_bytes{{{H}}} > 0)) or on () vector(0)", "percent",
               th=thresholds("green", 20, "orange", 60, "red"), decimals=0, desc="0 when the host has no swap (the Talos nodes)."), 3, 4)
    b.add(stat("Load 1m / CPUs", f"node_load1{{{H}}} / on (instance) count by (instance) (node_cpu_seconds_total{{{H}, mode=\"idle\"}})", "percentunit",
               th=thresholds("green", 0.8, "orange", 1.2, "red"), decimals=0), 3, 4)
    b.add(stat("CPUs", f"count(node_cpu_seconds_total{{{H}, mode=\"idle\"}})", "none", decimals=0), 3, 4)
    b.add(stat("RAM total", f"node_memory_MemTotal_bytes{{{H}}}", "bytes", decimals=0), 3, 4)
    b.add(stat("Hottest sensor", f"max(node_hwmon_temp_celsius{{{H}}})", "celsius", th=thresholds("green", 70, "orange", 85, "red"), decimals=0), 3, 4)

    b.add(ts("CPU by mode", [tgt(f"sum by (mode) (rate(node_cpu_seconds_total{{{H}, mode!=\"idle\"}}[$__rate_interval])) / scalar(count(node_cpu_seconds_total{{{H}, mode=\"idle\"}})) * 100", "{{mode}}")],
             "percent", stack=True, fill=40, minv=0, desc="Share of all cores. iowait means waiting on disk."), 8, 8)
    b.add(ts("Memory", [
        tgt(f"node_memory_MemTotal_bytes{{{H}}} - node_memory_MemAvailable_bytes{{{H}}}", "used", "A"),
        tgt(f"node_zfs_arc_size{{{H}}}", "ZFS cache (ARC, reclaimable)", "B"),
        tgt(f"node_memory_Cached_bytes{{{H}}} + node_memory_Buffers_bytes{{{H}}}", "page cache + buffers", "C"),
        tgt(f"node_memory_MemTotal_bytes{{{H}}}", "total", "D"),
    ], "bytes", minv=0, fill=0, overrides=[{"matcher": {"id": "byName", "options": "total"},
                                             "properties": [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}},
                                                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}}]}],
             desc="'used' = total - MemAvailable. On ZFS hosts it includes the ARC line, which the kernel can give back."), 8, 8)
    b.add(ts("Pressure (PSI, share of time stalled)", [
        tgt(f"rate(node_pressure_cpu_waiting_seconds_total{{{H}}}[$__rate_interval]) * 100", "cpu", "A"),
        tgt(f"rate(node_pressure_memory_waiting_seconds_total{{{H}}}[$__rate_interval]) * 100", "memory", "B"),
        tgt(f"rate(node_pressure_io_waiting_seconds_total{{{H}}}[$__rate_interval]) * 100", "io", "C"),
    ], "percent", minv=0, fill=0, desc="Time at least one task waited on the resource. Sustained memory pressure is the real out-of-RAM signal."), 8, 8)

    # One bar per device: btrfs subvolumes (yggdrasil) mount the same partition several times.
    b.add(bargauge("Disk space used", f"max by (device, fstype) (100 * (1 - node_filesystem_avail_bytes{{{H}, {FS}}} / node_filesystem_size_bytes{{{H}, {FS}}}))",
                   legend="{{device}} ({{fstype}})", desc="One bar per partition or pool; btrfs subvolumes share their partition's bar."), 8, 8)
    b.add(ts("Disk throughput (read above, write below)", [
        tgt(f"rate(node_disk_read_bytes_total{{{H}}}[$__rate_interval]) {PHYS_DISK}", "{{device}} {{model}} read", "A"),
        tgt(f"rate(node_disk_written_bytes_total{{{H}}}[$__rate_interval]) {PHYS_DISK}", "{{device}} {{model}} write", "B"),
    ], "Bps", fill=0), 8, 8)
    b.add(ts("Disk busy", [tgt(f"rate(node_disk_io_time_seconds_total{{{H}}}[$__rate_interval]) {PHYS_DISK} * 100", "{{device}} {{model}}")],
             "percent", minv=0, maxv=100, fill=0, desc="Share of time the disk had I/O in flight. Near 100% on a spinning disk means it's the bottleneck."), 8, 8)

    b.add(ts("Network (in above, out below)", [
        tgt(f"rate(node_network_receive_bytes_total{{{H}, {NIC}}}[$__rate_interval]) * 8", "{{device}} in", "A"),
        tgt(f"rate(node_network_transmit_bytes_total{{{H}, {NIC}}}[$__rate_interval]) * 8", "{{device}} out", "B"),
    ], "bps", fill=0), 8, 8)
    b.add(ts("Network errors and drops", [
        tgt(f"rate(node_network_receive_errs_total{{{H}, {NIC}}}[$__rate_interval]) + rate(node_network_transmit_errs_total{{{H}, {NIC}}}[$__rate_interval])", "{{device}} errors", "A"),
        tgt(f"rate(node_network_receive_drop_total{{{H}, {NIC}}}[$__rate_interval]) + rate(node_network_transmit_drop_total{{{H}, {NIC}}}[$__rate_interval])", "{{device}} drops", "B"),
    ], "pps", minv=0, fill=0), 8, 8)
    b.add(ts("Temperatures", [tgt(f"max by (chip) (node_hwmon_temp_celsius{{{H}}})", "{{chip}}")], "celsius", fill=0,
             desc="Hottest sensor per chip (coretemp/k10temp = CPU, nvme = SSD)."), 8, 8)

    host_var = query_var("host", "Host", "query_result(node_uname_info)",
                         regex='/instance="(?<value>[^"]+)".*nodename="(?<text>[^"]+)"/')
    return dashboard("Hosts", "homelab-hosts", ["homelab", "hosts"], b.panels, [DS_VAR, host_var],
                     "CPU, memory, disk and network for every host with node_exporter. Pick hosts at the top; each gets its own section.")


# ---------------------------------------------------------------------- k8s
def k8s():
    b = Board()
    N = 'namespace=~"$namespace"'
    ND = 'node=~"$node"'
    b.row("Cluster")
    b.add(stat("Nodes ready", 'sum(kube_node_status_condition{condition="Ready", status="true"}) or vector(0)', th=thresholds("red", 3, "green"), decimals=0,
               desc="Red when fewer than 3 nodes are Ready."), 3, 4)
    b.add(stat("Pods running", f'sum(kube_pod_status_phase{{phase="Running", {N}}})', decimals=0), 3, 4)
    b.add(stat("Not running", f'sum(kube_pod_status_phase{{phase=~"Pending|Failed|Unknown", {N}}}) or vector(0)',
               th=thresholds("green", 1, "red"), decimals=0, desc="Pending, Failed or Unknown. Completed jobs aren't counted."), 3, 4)
    b.add(stat("Restarts (24h)", f"sum(increase(kube_pod_container_status_restarts_total{{{N}}}[24h])) or vector(0)",
               th=thresholds("green", 1, "orange", 10, "red"), decimals=0), 3, 4)
    b.add(stat("CPU reserved", f'sum(kube_pod_container_resource_requests{{resource="cpu", {N}}} {RUNNING}) / sum(kube_node_status_allocatable{{resource="cpu"}}) * 100',
               "percent", th=PCT_T, decimals=0, desc="CPU reserved by pod requests, as a share of what nodes can allocate. Scheduling fails near 100%."), 3, 4)
    b.add(stat("CPU used", f'sum(rate(container_cpu_usage_seconds_total{{{CTR}, {N}}}[5m])) / sum(kube_node_status_allocatable{{resource="cpu"}}) * 100',
               "percent", th=PCT_T, decimals=0, graph="area"), 3, 4)
    b.add(stat("RAM reserved", f'sum(kube_pod_container_resource_requests{{resource="memory", {N}}} {RUNNING}) / sum(kube_node_status_allocatable{{resource="memory"}}) * 100',
               "percent", th=PCT_T, decimals=0), 3, 4)
    b.add(stat("RAM used", f'sum(container_memory_working_set_bytes{{{CTR}, {N}}}) / sum(kube_node_status_allocatable{{resource="memory"}}) * 100',
               "percent", th=PCT_T, decimals=0, graph="area", desc="Working set: what the kernel would OOM-kill on."), 3, 4)

    b.add(table("Nodes", [
        ("CPU alloc", f'sum by (node) (kube_node_status_allocatable{{resource="cpu", {ND}}})', "none"),
        ("CPU req %", f'sum by (node) (kube_pod_container_resource_requests{{resource="cpu", {ND}}} {RUNNING}) / sum by (node) (kube_node_status_allocatable{{resource="cpu", {ND}}}) * 100', "percent"),
        ("CPU used %", f'sum by (node) (rate(container_cpu_usage_seconds_total{{{CTR}, {ND}}}[5m])) / sum by (node) (kube_node_status_allocatable{{resource="cpu", {ND}}}) * 100', "percent"),
        ("Mem alloc", f'sum by (node) (kube_node_status_allocatable{{resource="memory", {ND}}})', "bytes"),
        ("Mem req %", f'sum by (node) (kube_pod_container_resource_requests{{resource="memory", {ND}}} {RUNNING}) / sum by (node) (kube_node_status_allocatable{{resource="memory", {ND}}}) * 100', "percent"),
        ("Mem limit %", f'sum by (node) (kube_pod_container_resource_limits{{resource="memory", {ND}}} {RUNNING}) / sum by (node) (kube_node_status_allocatable{{resource="memory", {ND}}}) * 100', "percent"),
        ("Mem used %", f'sum by (node) (container_memory_working_set_bytes{{{CTR}, {ND}}}) / sum by (node) (kube_node_status_allocatable{{resource="memory", {ND}}}) * 100', "percent"),
        ("Pods", f'count by (node) (kube_pod_info{{{ND}}} {RUNNING})', "none"),
        ("Pod cap", f'sum by (node) (kube_node_status_allocatable{{resource="pods", {ND}}})', "none"),
    ], key=["node"], sort="CPU used %",
        desc="req = reserved by pod requests; used = actual. Limit % over 100 means memory is overcommitted: fine until every pod uses its limit at once."), 24, 6)

    b.add(ts("CPU per node: used (solid) vs requested (dashed)", [
        tgt(f"sum by (node) (rate(container_cpu_usage_seconds_total{{{CTR}, {ND}}}[$__rate_interval]))", "{{node}} used", "A"),
        tgt(f'sum by (node) (kube_pod_container_resource_requests{{resource="cpu", {ND}}} {RUNNING})', "{{node}} requested", "B"),
    ], "none", fill=0, minv=0, desc="Cores.", overrides=[{"matcher": {"id": "byRegexp", "options": ".*requested"},
                                                          "properties": [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}}]}]), 12, 8)
    b.add(ts("Memory per node: working set (solid) vs requested (dashed)", [
        tgt(f"sum by (node) (container_memory_working_set_bytes{{{CTR}, {ND}}})", "{{node}} used", "A"),
        tgt(f'sum by (node) (kube_pod_container_resource_requests{{resource="memory", {ND}}} {RUNNING})', "{{node}} requested", "B"),
    ], "bytes", fill=0, minv=0, overrides=[{"matcher": {"id": "byRegexp", "options": ".*requested"},
                                            "properties": [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}}]}]), 12, 8)

    b.row("Namespaces")
    b.add(table("Namespaces", [
        ("Pods", f'count by (namespace) (kube_pod_info{{{N}}} {RUNNING})', "none"),
        ("CPU used", f"sum by (namespace) (rate(container_cpu_usage_seconds_total{{{CTR}, {N}}}[5m]))", "none"),
        ("CPU req", f'sum by (namespace) (kube_pod_container_resource_requests{{resource="cpu", {N}}} {RUNNING})', "none"),
        ("CPU use/req %", f'sum by (namespace) (rate(container_cpu_usage_seconds_total{{{CTR}, {N}}}[5m])) / sum by (namespace) (kube_pod_container_resource_requests{{resource="cpu", {N}}} {RUNNING}) * 100', "percent", OVER_REQ_T),
        ("Mem used", f"sum by (namespace) (container_memory_working_set_bytes{{{CTR}, {N}}})", "bytes"),
        ("Mem req", f'sum by (namespace) (kube_pod_container_resource_requests{{resource="memory", {N}}} {RUNNING})', "bytes"),
        ("Mem limit", f'sum by (namespace) (kube_pod_container_resource_limits{{resource="memory", {N}}} {RUNNING})', "bytes"),
        ("Mem use/req %", f'sum by (namespace) (container_memory_working_set_bytes{{{CTR}, {N}}}) / sum by (namespace) (kube_pod_container_resource_requests{{resource="memory", {N}}} {RUNNING}) * 100', "percent", OVER_REQ_T),
        ("Restarts 24h", f"sum by (namespace) (increase(kube_pod_container_status_restarts_total{{{N}}}[24h]))", "none"),
    ], key=["namespace"], sort="Mem used",
        desc="use/req over 100% means the namespace uses more than it reserved: the scheduler is packing on a promise that isn't kept. Blank = no requests set."), 24, 10)
    b.add(ts("CPU by namespace", [tgt(f"sum by (namespace) (rate(container_cpu_usage_seconds_total{{{CTR}, {N}}}[$__rate_interval]))", "{{namespace}}")],
             "none", stack=True, fill=30, minv=0, desc="Cores."), 12, 9)
    b.add(ts("Memory by namespace (working set)", [tgt(f"sum by (namespace) (container_memory_working_set_bytes{{{CTR}, {N}}})", "{{namespace}}")],
             "bytes", stack=True, fill=30, minv=0), 12, 9)
    b.add(ts("Pod network by namespace (in above, out below)", [
        tgt(f'sum by (namespace) (rate(container_network_receive_bytes_total{{job="kubelet", interface="eth0", {N}}}[$__rate_interval]) * 8)', "{{namespace}} in", "A"),
        tgt(f'sum by (namespace) (rate(container_network_transmit_bytes_total{{job="kubelet", interface="eth0", {N}}}[$__rate_interval]) * 8)', "{{namespace}} out", "B"),
    ], "bps", fill=0, desc="Pod-network traffic (eth0). hostNetwork pods are not included."), 24, 9)

    b.row("Pods and containers")
    b.add(bargauge("Top 15 pods by CPU", f"topk(15, sum by (namespace, pod) (rate(container_cpu_usage_seconds_total{{{CTR}, {N}}}[5m])))",
                   unit="none", legend="{{namespace}}/{{pod}}", maxv=None, th=thresholds("blue"), desc="Cores."), 12, 10)
    b.add(bargauge("Top 15 pods by memory", f"topk(15, sum by (namespace, pod) (container_memory_working_set_bytes{{{CTR}, {N}}}))",
                   unit="bytes", legend="{{namespace}}/{{pod}}", maxv=None, th=thresholds("blue")), 12, 10)
    b.add(bargauge("Closest to memory limit (OOM risk)", f'topk(15, sum by (namespace, pod, container) (container_memory_working_set_bytes{{{CTR}, {N}}}) / sum by (namespace, pod, container) (kube_pod_container_resource_limits{{resource="memory", {N}}}) * 100)',
                   legend="{{namespace}}/{{pod}}/{{container}}", th=thresholds("green", 80, "orange", 95, "red"),
                   desc="Working set as a share of the container's memory limit. At 100% the kernel kills it (OOMKilled). Containers without a limit aren't shown."), 12, 10)
    b.add(bargauge("CPU throttling", f"topk(15, sum by (namespace, pod, container) (rate(container_cpu_cfs_throttled_periods_total{{{CTR}, {N}}}[5m])) / sum by (namespace, pod, container) (rate(container_cpu_cfs_periods_total{{{CTR}, {N}}}[5m])) * 100) > 1",
                   legend="{{namespace}}/{{pod}}/{{container}}", th=thresholds("green", 25, "orange", 50, "red"),
                   desc="Share of scheduling periods the container hit its CPU limit. High values mean the limit is slowing it down. Only containers above 1% are listed."), 12, 10)

    restarts = f"(sum by (namespace, pod, container) (increase(kube_pod_container_status_restarts_total{{{N}}}[24h])) > 0.5)"
    b.add(table("Restarts in the last 24h", [
        ("Restarts", f"({restarts} * on (namespace, pod, container) group_left (reason) max by (namespace, pod, container, reason) "
                     f"(kube_pod_container_status_last_terminated_reason{{{N}}})) "
                     f"or ({restarts} unless on (namespace, pod, container) kube_pod_container_status_last_terminated_reason{{{N}}})", "none"),
    ], key=["namespace", "pod", "container", "reason"], sort="Restarts",
        desc="reason = why the last run ended: OOMKilled = memory limit, Error = non-zero exit. Empty is good."), 12, 8)
    b.add(table("Pods not ready", [
        ("Not ready", f'(sum by (namespace, pod) (kube_pod_status_ready{{condition="false", {N}}}) > 0) * on (namespace, pod) group_left (phase) '
                      f'max by (namespace, pod, phase) (kube_pod_status_phase{{phase=~"Pending|Running|Unknown", {N}}} == 1)', "none"),
    ], key=["namespace", "pod", "phase"], sort="Not ready", desc="Pods that exist but aren't passing readiness. Completed jobs are excluded. Empty is good."), 12, 8)

    def kind(expr, k, label):
        return f'label_replace(label_replace({expr}, "workload", "$1", "{label}", "(.+)"), "kind", "{k}", "", "")'
    missing = " or ".join([
        kind(f"kube_deployment_status_replicas_unavailable{{{N}}} > 0", "Deployment", "deployment"),
        kind(f"(kube_statefulset_replicas{{{N}}} - kube_statefulset_status_replicas_ready{{{N}}}) > 0", "StatefulSet", "statefulset"),
        kind(f"kube_daemonset_status_number_unavailable{{{N}}} > 0", "DaemonSet", "daemonset"),
    ])
    b.add(table("Workloads missing replicas", [
        ("Missing", f"sum by (namespace, kind, workload) ({missing})", "none"),
    ], key=["namespace", "kind", "workload"], sort="Missing",
        desc="Empty is good. Each row is a workload with fewer ready replicas than it wants."), 24, 6)

    b.row("Storage")
    b.add(bargauge("PVC usage", f"100 * kubelet_volume_stats_used_bytes{{{N}}} / kubelet_volume_stats_capacity_bytes{{{N}}}",
                   legend="{{namespace}}/{{persistentvolumeclaim}}", desc="Only mounted volumes report usage."), 12, 12)
    b.add(table("PVCs", [
        ("Used", f"max by (namespace, persistentvolumeclaim) (kubelet_volume_stats_used_bytes{{{N}}})", "bytes"),
        ("Size", f"max by (namespace, persistentvolumeclaim) (kubelet_volume_stats_capacity_bytes{{{N}}})", "bytes"),
        ("Used %", f"max by (namespace, persistentvolumeclaim) (100 * kubelet_volume_stats_used_bytes{{{N}}} / kubelet_volume_stats_capacity_bytes{{{N}}})", "percent"),
        ("Inodes %", f"max by (namespace, persistentvolumeclaim) (100 * kubelet_volume_stats_inodes_used{{{N}}} / kubelet_volume_stats_inodes{{{N}}})", "percent"),
    ], key=["namespace", "persistentvolumeclaim"], sort="Used %"), 12, 12)

    ns_var = query_var("namespace", "Namespace", "label_values(kube_namespace_status_phase, namespace)", all_value=".*")
    node_var = query_var("node", "Node", "label_values(kube_node_info, node)", all_value=".*")
    return dashboard("Kubernetes Resources", "k8s-resources", ["kubernetes", "resources"], b.panels,
                     [DS_VAR, ns_var, node_var],
                     "Requests vs usage per node and namespace, top pods, OOM and throttling risk, restarts, missing replicas, PVC space.")


def write(name, fname, comment, board):
    body = json.dumps(board, indent=2)
    yaml = (f"---\n# Generated by scripts/grafana/gen_hosts_k8s_dashboards.py; edit that, not this.\n"
            f"# {comment}\napiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {name}\n"
            # Grafana's ${__field.labels.x} breaks Flux postBuild envsubst ("missing closing brace").
            f"  annotations:\n    kustomize.toolkit.fluxcd.io/substitute: disabled\n"
            f"  labels:\n    grafana_dashboard: \"1\"\ndata:\n  {fname}: |\n"
            + "\n".join("    " + line for line in body.splitlines()) + "\n")
    (OUT / f"{name}.yaml").write_text(yaml)
    print("wrote", OUT / f"{name}.yaml", len(board["panels"]), "panels")


if __name__ == "__main__":
    write("grafana-dashboard-hosts", "hosts.json", "CPU, memory, disk and network per host (node_exporter).", hosts())
    write("grafana-dashboard-k8s-resources", "k8s-resources.json", "Kubernetes requests vs usage, pod health, storage.", k8s())
