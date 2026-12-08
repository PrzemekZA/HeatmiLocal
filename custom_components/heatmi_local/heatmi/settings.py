"""Pure settings model; preserve both existing dictionary formats."""

from .dictionary_overrides import HeatmiDictionaryOverrides as Overrides, HeatmiDictionarySection as Section


def dictionary_groups(resolver):
    """Present protocol groups without changing persistent data or identities."""
    dictionary = resolver.dictionary.to_dict()
    overrides = resolver.overrides
    groups = []

    def row(section, key, name, identifier):
        return {"section": section.value if section else None, "key": key, "id": str(identifier),
                "original": name, "custom": overrides.get_override(section, key) if section else None}

    def add(key, title, rows, number=None):
        groups.append({"key": key, "title": title, "number": number, "rows": rows})

    add("module", "module", [row(Section.MODULE_STATUS_NAMES, Overrides.module_status_key(int(k)), v, k)
                             for k, v in sorted(dictionary["module_status"]["definitions"].items(), key=lambda p: int(p[0]))])
    add("system", "system", [row(Section.SYSTEM_STATUS_NAMES, Overrides.system_status_key(p["index"], p["format"]), p["name"], p["index"])
                             for p in sorted(dictionary["system_status"]["definitions"], key=lambda p: p["index"])])
    config = dictionary["configuration"]
    definitions = {g["index"]: g for g in config["groups"]}
    for index in sorted(set(definitions) | {int(k) for k in config["parameter_groups"]}):
        group = definitions.get(index)
        rows = []
        title = ""
        if group is not None:
            key = Overrides.group_key(group["id"])
            title = overrides.get_override(Section.GROUP_NAMES, key) or group["name"]
            rows.append(row(Section.GROUP_NAMES, key, group["name"], group["id"]))
        rows.extend(row(Section.PARAMETER_NAMES, Overrides.parameter_key(p["id"]), p["name"], p["id"])
                    for p in sorted(config["parameter_groups"].get(str(index), []), key=lambda p: p["index"]))
        add(f"parameter:{index}", title, rows, f"{index + 1:02d}")
    # Keep enum dictionaries separate; their names may be shared by many parameters.
    enums = []
    for key, items in sorted(config["enum_dictionaries"].items(), key=lambda p: int(p[0])):
        for item in sorted(items, key=lambda p: p["index"]):
            value = row(Section.CONFIGURATION_ENUMS, Overrides.configuration_enum_key(int(key), item["index"]), item["name"], item["id"])
            value["subgroup"] = key
            enums.append(value)
    for key, name in sorted(dictionary["system_status"]["enums"].items(), key=lambda p: int(p[0])):
        value = row(Section.SYSTEM_STATUS_ENUMS, Overrides.system_enum_key(int(key)), name, key)
        value["subgroup"] = "system"
        enums.append(value)
    add("enums", "enums", enums)
    for key in ("energy_statistics_names", "error_descriptions"):
        add(key, key, [row(None, k, v, k) for k, v in sorted(dictionary[key].items(), key=lambda p: int(p[0]))])
    return groups


def apply_edits(resolver, edits):
    """Apply only names of known definitions; keep unlisted overrides intact."""
    allowed = {(r["section"], r["key"]) for g in dictionary_groups(resolver) for r in g["rows"] if r["section"]}
    result = resolver.overrides.clone()
    seen = set()
    for edit in edits:
        identity = (edit["section"], edit["key"])
        if identity not in allowed or identity in seen:
            raise ValueError("Unknown or duplicate dictionary entry.")
        seen.add(identity)
        result.set_override(Section(identity[0]), identity[1], edit["name"])
    return result


def import_overrides(current, document, mode):
    """Import existing schema v1, with explicit merge semantics."""
    incoming = Overrides.from_dict(document)
    if not incoming.matches_device(current.device_id):
        raise ValueError("Dictionary belongs to another device.")
    if mode not in ("fill", "merge", "replace"):
        raise ValueError("Invalid import mode.")
    result = current.clone()
    if mode == "replace":
        result.clear()
    for section in Section:
        for key, name in incoming.get_section(section).items():
            if mode != "fill" or not result.has_override(section, key):
                result.set_override(section, key, name)
    return result


def override_diff(before, after):
    """Preview exact changes, including entries not currently present on device."""
    changes = []
    for section in Section:
        old, new = before.get_section(section), after.get_section(section)
        for key in sorted(old.keys() | new.keys()):
            if old.get(key) != new.get(key):
                changes.append({"section": section.value, "key": key, "before": old.get(key), "after": new.get(key)})
    return changes
