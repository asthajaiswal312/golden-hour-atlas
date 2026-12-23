"""Golden Hour Atlas engine: road times, 1 km segments, priority, optimiser."""
import json, math, os, requests, pulp
D = json.load(open(os.path.join(os.path.dirname(__file__), "data.json")))
OSRM = os.getenv("OSRM_URL", "https://router.project-osrm.org")
SPEED = {"day": 1.0, "night": 1.15, "monsoon": 1.4}   # assumed time multipliers
CAPS = ("ct", "neuro", "ortho", "blood", "icu", "open_24x7")
POLICY_FLAGS = ("cashless_scheme_designated",)
HOSPITAL_FLAGS = CAPS + POLICY_FLAGS

def km(a, b):
    x = math.radians(b[0]-a[0]) * math.cos(math.radians((a[1]+b[1])/2))
    return 6371 * math.hypot(x, math.radians(b[1]-a[1]))

def get(path):
    r = requests.get(OSRM + path, timeout=30); r.raise_for_status(); return r.json()

def fmt(pts): return ";".join(f"{p[0]:.5f},{p[1]:.5f}" for p in pts)

def segments(line):
    out, travelled = [line[0]], 0
    for a, b in zip(line, line[1:]):
        d = km(a, b)
        while d and travelled + d >= len(out):
            f = (len(out)-travelled)/d
            out.append([a[0]+(b[0]-a[0])*f, a[1]+(b[1]-a[1])*f])
        travelled += d
    return out

def matrix(src, dst):
    """Minutes from every src to every dst (OSRM table service)."""
    rows = []
    for i in range(0, len(src), 60):
        s = src[i:i+60]; n = len(s)
        q = f"?sources={';'.join(map(str, range(n)))}&destinations={';'.join(map(str, range(n, n+len(dst))))}"
        rows += get(f"/table/v1/driving/{fmt(s+dst)}{q}")["durations"]
    return [[1e4 if v is None else v/60 for v in r] for r in rows]

def build():
    pts = D["bases"] + [s[1] for s in D["sites"]]
    hos = [h["ll"] for h in D["hospitals"]]
    try:
        response = get(
            f"/route/v1/driving/{fmt(D['route'])}?overview=full&geometries=geojson"
        )
        routes = response.get("routes")
        if not routes or not routes[0].get("geometry", {}).get("coordinates"):
            raise ValueError("OSRM returned no usable route geometry")
        line = routes[0]["geometry"]["coordinates"]
        seg = segments(line)
        if len(seg) < 2:
            raise ValueError("OSRM route is too short to segment")
        amb = [list(c) for c in zip(*matrix(pts, seg))]
        hosp, source = matrix(seg, hos), "OSRM road network"
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError):
        seg = segments(D["route"])
        est = lambda a, b: km(a, b)*1.3     # 1.3 road factor at 60 km/h
        amb = [[est(p, s) for p in pts] for s in seg]
        hosp, source = [[est(s, h) for h in hos] for s in seg], "ESTIMATE (OSRM unreachable)"
    risk = [1+sum(w*math.exp(-(km(s, (x, y))/6)**2) for x, y, w in D["blackspots"]) for s in seg]
    return dict(seg=seg, amb=amb, hosp=hosp, risk=risk, source=source)

def capable(hospitals=None):
    hospitals = D["hospitals"] if hospitals is None else hospitals
    return {j for j, h in enumerate(hospitals) if all(h[c] for c in CAPS)}

def evaluate(G, profile, sites=(), ups=(), base_indices=None, hospital_indices=None):
    m = SPEED[profile]
    existing = list(range(len(D["bases"]))) if base_indices is None else list(base_indices)
    B = existing + [len(D["bases"])+i for i in sites]
    H = (capable() if hospital_indices is None else set(hospital_indices)) | set(ups)
    out = []
    for i in range(len(G["seg"])):
        b = min(B, key=lambda j: G["amb"][i][j], default=None)
        h = min(H, key=lambda j: G["hosp"][i][j], default=None)
        r = G["amb"][i][b]*m if b is not None else 1e6
        t = G["hosp"][i][h]*m if h is not None else 1e6
        out.append(dict(base=b, hosp=h, response=r, transport=t, total=5+r+12+t))
    return out

def coverage(G, ev):
    return 100*sum(r for r, e in zip(G["risk"], ev) if e["total"] <= 60)/sum(G["risk"])

def greedy(G, profile, nb, nu, base_indices=None, hospital_indices=None):
    sites, ups = [], []
    cap = capable() if hospital_indices is None else set(hospital_indices)
    def score(s, u):
        ev = evaluate(G, profile, s, u, base_indices, cap)
        return (coverage(G, ev), -sum(r*max(0, e["total"]-60) for r, e in zip(G["risk"], ev)))
    while len(sites) < nb or len(ups) < nu:
        opts = []
        if len(sites) < nb: opts += [(sites+[i], ups) for i in range(len(D["sites"])) if i not in sites]
        if len(ups) < nu: opts += [(sites, ups+[j]) for j in range(len(D["hospitals"])) if j not in cap and j not in ups]
        if not opts: break
        sites, ups = max(opts, key=lambda o: score(*o))
    return sites, ups

def optimise(G, profile, nb, nu, base_indices=None, hospital_indices=None):
    """Maximal Covering Location model, solved exactly with PuLP/CBC."""
    m, n0 = SPEED[profile], len(D["bases"])
    cap = capable() if hospital_indices is None else set(hospital_indices)
    existing = list(range(n0)) if base_indices is None else list(base_indices)
    P = pulp.LpProblem("mclp", pulp.LpMaximize)
    x = pulp.LpVariable.dicts("base", range(len(D["sites"])), cat="Binary")
    u = pulp.LpVariable.dicts("up", [j for j in range(len(D["hospitals"])) if j not in cap], cat="Binary")
    y = pulp.LpVariable.dicts("cov", range(len(G["seg"])), 0, 1)
    P += pulp.lpSum(G["risk"][i]*y[i] for i in y)
    P += pulp.lpSum(x.values()) <= nb
    P += pulp.lpSum(u.values()) <= nu
    for i in y:
        pairs = []
        for b in existing + list(range(n0, n0+len(D["sites"]))):
            for h in range(len(D["hospitals"])):
                if 17+m*(G["amb"][i][b]+G["hosp"][i][h]) <= 60:
                    z = pulp.LpVariable(f"z_{i}_{b}_{h}", 0, 1); pairs.append(z)
                    if b >= n0: P += z <= x[b-n0]
                    if h not in cap: P += z <= u[h]
        P += y[i] <= pulp.lpSum(pairs)
    try:
        P.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=20))
        if P.status != 1: raise pulp.PulpSolverError
        return [i for i in x if x[i].value() > .5], [j for j in u if u[j].value() > .5], "PuLP exact"
    except pulp.PulpSolverError:
        return (
            *greedy(G, profile, nb, nu, existing, cap),
            "Greedy fallback",
        )
