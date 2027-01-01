# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later

"""What SKAI asks Colibrì itself. skai_engine.py runs this file with the Python of Colibrì's bundle:

    python3 skai_colibri.py <Colibrì's app folder> <models folder> scan
    python3 skai_colibri.py <Colibrì's app folder> <models folder> versions <owner/repository>
    python3 skai_colibri.py <Colibrì's app folder> <models folder> add <owner/repository> <version>

scan looks at this computer (memory, processor, cards, disk: measured, a few seconds) and says which models
of Colibrì's catalog run here and which one suits it best. versions judges the files of a Hugging Face
repository in the same way; add puts one of them in the catalog, so that Colibrì can install it.
One JSON object on stdout; {"error": …} when it can't be done."""

import dataclasses
import json
import os
import re
import sys
import urllib.request

USABLE = 1.0            # tokens a second: below it a model that is read from the disk is not recommended
IN_MEMORY = ("gpu", "hybrid", "ram")
SHOWN = 6               # versions of a repository


def _row(row):
    entry, est = row["entry"], row.get("est") or {}
    return {"id": entry.id, "name": entry.name, "repo": entry.repo, "gb": entry.disk_gb, "rank": entry.rank,
            "ram_min": entry.ram_min_gb, "ram_good": entry.ram_good_gb, "about": entry.summary,
            "license": entry.license_note or "", "fits": row["fits"], "status": row["status"],
            "reason": row["reason"], "recommended": bool(row["recommended"]), "tier": est.get("tier") or "",
            "where": est.get("where") or "", "speed": est.get("tok_s") or 0, "backend": est.get("backend") or ""}


def recommend(rows, rank, worth):
    """Colibrì's own choice, but for one case: on a small computer it may choose a big model that is read from
    the disk at every word, minutes for an answer. Then the most capable of those that stay in the memory and
    are not as slow as that; when all are, the one worth the most for its speed."""
    chosen = next((r for r in rows if r["recommended"]), None)
    est = (chosen or {}).get("est") or {}
    if chosen and (est.get("tier") != "ssd" or est["tok_s"] >= USABLE):
        return
    here = [r for r in rows if r["fits"] and (r.get("est") or {}).get("tier") in IN_MEMORY]
    if here:
        if chosen:
            chosen["recommended"] = False
        quick = [r for r in here if r["est"]["tok_s"] >= USABLE]
        (max(quick, key=rank) if quick else max(here, key=worth))["recommended"] = True


def _machine_file():
    import setup_flow
    return os.path.join(setup_flow.setup_home(), "machine.json")


def scan(models):
    import launch_models
    import model_fit
    import setup_flow
    import setup_hw
    hw = setup_hw.detect(models)
    fit = setup_flow.machine_fit(hw, models)
    os.makedirs(setup_flow.setup_home(), exist_ok=True)
    with open(_machine_file(), "w", encoding="utf-8") as f:
        json.dump({"hw": hw, "fit": fit}, f)
    added = {m.get("id") for m in launch_models.added_entries()}        # found by the user: not advice
    rows = [r for r in setup_flow._recommend_for(hw, models, fit=fit)
            if r["entry"].modality == "text" and r["entry"].id not in added]
    recommend(rows, lambda r: r["entry"].rank, model_fit.worth)
    return {"machine": model_fit.describe(fit), "ram": hw["memory"].get("total") or 0,
            "archs": sorted(launch_models.ARCH_FAMILY), "models": [_row(r) for r in rows]}


def _here(models):
    """launch.Machine as scan() measured it, without measuring again and without the catalog's rows."""
    import launch
    import setup_flow
    with open(_machine_file(), encoding="utf-8") as f:
        seen = json.load(f)
    here = launch.Machine.__new__(launch.Machine)
    here.data_dir, here.gpu, here.requested = models, "auto", "auto"
    here.root = setup_flow.models_root_for(None, models)
    here.hw, here.fit = seen["hw"], seen["fit"]
    here._backends, here._suggested, here.rows, here.items = {}, {}, [], []
    return here


def experts(head):
    """Whether the header of a GGUF says that the model is a mixture of experts (head: its first bytes)."""
    at = head.find(b".expert_count")
    if at < 0:
        return False
    at += len(b".expert_count") + 4         # the type, then a 32 bit number
    return int.from_bytes(head[at:at + 4], "little") > 0


def _source(repo):
    """The repository as Colibrì sees it. Colibrì takes every model of the Hub for a mixture of experts, of which
    only a part must be in the memory; one that is not must be there whole."""
    import launch_models
    source = launch_models.hub_source(repo)
    if not source.verified:
        files = launch_models.versions(source)
        if files:
            first = next(p for p, _ in launch_models.repo_files(repo)
                         if p.endswith(".gguf") and not launch_models.SKIP.search(p))
            ask = urllib.request.Request(f"{launch_models.HUB}/{repo}/resolve/main/{first}",
                                         headers={"Range": "bytes=0-1048575", "User-Agent": "skai-manager"})
            with urllib.request.urlopen(ask, timeout=30) as answer:
                head = answer.read(1 << 20)
            if not experts(head):
                source = dataclasses.replace(source, dense_share=1.0, size_class="small")
    return source


def versions(models, repo):
    import launch_models
    source, here = _source(repo), _here(models)
    found = launch_models.versions(source)
    best = here.suggest(source, found)
    out = []
    for v in found:
        row = _row(here.judge(launch_models.entry_for(source, v, vision=False, save=False)))
        out.append(dict(row, version=v["label"], recommended=bool(best) and v["label"] == best["label"]))
    if best:            # the ones nearest in size to the suggested one: a repository may have thirty
        near = sorted(out, key=lambda r: (not r["fits"], abs(r["gb"] - best["bytes"] / 1e9)))[:SHOWN]
        out = [r for r in out if r in near]
    return {"repo": repo, "versions": out}


def add(repo, version):
    import launch_models
    source = _source(repo)
    found = next((v for v in launch_models.versions(source) if v["label"].lower() == version.lower()), None)
    if found is None:
        raise ValueError(f"{repo} has no version {version}.")
    return {"id": launch_models.entry_for(source, found, vision=False).id}


def main(argv):
    app, models, what, *rest = argv
    sys.path.insert(0, app)
    if rest and not re.fullmatch(r"[\w.-]+/[\w.-]+", rest[0]):
        raise ValueError(f"{rest[0]} is not a Hugging Face repository (owner/name).")
    return {"scan": scan, "versions": versions, "add": lambda _models, *a: add(*a)}[what](models, *rest)


if __name__ == "__main__":
    out, sys.stdout = sys.stdout, sys.stderr        # what Colibrì prints must not mix with the answer
    try:
        answer = main(sys.argv[1:])
    except Exception as e:
        answer = {"error": str(e) or e.__class__.__name__}
    print(json.dumps(answer), file=out)
