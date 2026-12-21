"""Extract the telemetry API schema embedded in StarCitizen.exe.

The game embeds its gRPC schema as serialized FileDescriptorProto blobs. This
finds the ones under sc/game/telemetry/, checks that they load into a
descriptor pool, and writes them as one FileDescriptorSet (.desc) that the
client loads at runtime (no code generation needed). It also writes a readable
.proto-style listing next to it.

The schema belongs to Cloud Imperium Games, so the output goes in schema/,
which is git-ignored. StarEdge re-extracts it by itself when a channel's game
build changes (see telemetry.ensure_schema); tools/extract_protos.py runs it
by hand.
"""
import argparse
import re
import sys
from pathlib import Path

from google.protobuf import descriptor_pb2, descriptor_pool


# FileDescriptorProto fields: number -> wire type (2 = length-delimited, 0 = varint)
FDP_FIELDS = {1: 2, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 0, 11: 0, 12: 2, 14: 0}


def read_varint(buf, pos):
    result = shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            break
    raise ValueError("bad varint")


def walk_fdp(buf, start):
    """Return the end offset of a FileDescriptorProto starting at `start`:
    read fields while they look like FileDescriptorProto fields."""
    pos = start
    seen_name = False
    while pos < len(buf):
        try:
            tag, p = read_varint(buf, pos)
        except ValueError:
            break
        field, wire = tag >> 3, tag & 7
        if FDP_FIELDS.get(field) != wire or (field == 1 and seen_name):
            break
        try:
            if wire == 2:
                length, p = read_varint(buf, p)
                if p + length > len(buf):
                    break
                p += length
            else:
                _, p = read_varint(buf, p)
        except ValueError:
            break
        seen_name |= field == 1
        pos = p
    return pos


def find_descriptors(data, prefix=b"sc/game/telemetry/"):
    found = {}
    for m in re.finditer(re.escape(prefix) + rb"[a-z0-9_/]+\.proto", data):
        name = m.group(0)
        start = m.start() - 2  # 0x0A tag + 1-byte length (names are < 128 bytes)
        if start < 0 or data[start] != 0x0A or data[start + 1] != len(name):
            continue
        end = walk_fdp(data, start)
        fdp = descriptor_pb2.FileDescriptorProto()
        try:
            fdp.ParseFromString(data[start:end])
        except Exception:
            continue
        if fdp.name != name.decode() or not (fdp.message_type or fdp.service or fdp.enum_type):
            continue  # a bare string or a dependency list entry, not a descriptor
        # keep the largest blob per file name
        if fdp.name not in found or fdp.ByteSize() > found[fdp.name].ByteSize():
            found[fdp.name] = fdp
    return found


def ordered(fdps):
    """Dependencies first."""
    out, done = [], set()

    def visit(name):
        if name in done or name not in fdps:
            return
        done.add(name)
        for dep in fdps[name].dependency:
            visit(dep)
        out.append(fdps[name])

    for n in sorted(fdps):
        visit(n)
    return out


LABEL = {1: "optional ", 2: "required ", 3: "repeated "}
TYPE = {1: "double", 2: "float", 3: "int64", 4: "uint64", 5: "int32", 6: "fixed64",
        7: "fixed32", 8: "bool", 9: "string", 12: "bytes", 13: "uint32", 15: "sfixed32",
        16: "sfixed64", 17: "sint32", 18: "sint64"}


def listing(fdps):
    lines = []

    def enum(e, ind):
        lines.append(f"{ind}enum {e.name} {{")
        for v in e.value:
            lines.append(f"{ind}  {v.name} = {v.number};")
        lines.append(f"{ind}}}")

    def msg(m, ind):
        lines.append(f"{ind}message {m.name} {{")
        for e in m.enum_type:
            enum(e, ind + "  ")
        for n in m.nested_type:
            if not n.options.map_entry:
                msg(n, ind + "  ")
        for f in m.field:
            t = f.type_name.lstrip(".") if f.type_name else TYPE.get(f.type, str(f.type))
            lab = "optional " if f.proto3_optional else ("repeated " if f.label == 3 else "")
            oneof = ""
            if f.HasField("oneof_index") and not f.proto3_optional:
                oneof = f"  // oneof {m.oneof_decl[f.oneof_index].name}"
            lines.append(f"{ind}  {lab}{t} {f.name} = {f.number};{oneof}")
        lines.append(f"{ind}}}")

    for fdp in fdps:
        lines.append(f"// ===== {fdp.name}  (package {fdp.package})")
        for e in fdp.enum_type:
            enum(e, "")
        for m in fdp.message_type:
            msg(m, "")
        for s in fdp.service:
            lines.append(f"service {s.name} {{")
            for meth in s.method:
                ss = "stream " if meth.server_streaming else ""
                lines.append(f"  rpc {meth.name}({meth.input_type.lstrip('.')}) returns "
                             f"({ss}{meth.output_type.lstrip('.')});")
            lines.append("}")
        lines.append("")
    return "\n".join(lines)


def exe_version(data):
    m = re.search(rb"F\x00i\x00l\x00e\x00V\x00e\x00r\x00s\x00i\x00o\x00n\x00(?:\x00\x00)+((?:[0-9.,]\x00)+)", data)
    return m.group(1).decode("utf-16-le").replace(",", ".") if m else "unknown"


def extract(exe, out):
    """Write out/telemetry.desc, telemetry.proto.txt and VERSION from a
    StarCitizen.exe. Returns (version, files)."""
    data = Path(exe).read_bytes()
    fdps = find_descriptors(data)
    if not fdps:
        raise ValueError(f"no telemetry schema found in {exe}")
    files = ordered(fdps)

    pool = descriptor_pool.DescriptorPool()
    for fdp in files:
        pool.Add(fdp)  # raises if a dependency is missing or the blob is broken
    for fdp in files:
        pool.FindFileByName(fdp.name)

    version = exe_version(data)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fds = descriptor_pb2.FileDescriptorSet(file=files)
    # VERSION last: it marks the set as complete for ensure_schema
    (out / "telemetry.desc").write_bytes(fds.SerializeToString())
    (out / "telemetry.proto.txt").write_text(
        f"// Extracted from StarCitizen.exe {version}\n" + listing(files))
    (out / "VERSION").write_text(version + "\n")
    return version, files


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("exe", nargs="?", type=Path,
                    help="StarCitizen.exe (default: the LIVE channel's, from the game folder)")
    ap.add_argument("-o", "--out", type=Path, help="output folder (default: StarEdge's schema/LIVE)")
    args = ap.parse_args()
    from . import paths
    args.exe = args.exe or paths.game_root() / "LIVE" / "Bin64" / "StarCitizen.exe"
    args.out = args.out or paths.SCHEMA_DIR / "LIVE"
    try:
        version, files = extract(args.exe, args.out)
    except ValueError as e:
        sys.exit(str(e))
    for fdp in files:
        print(f"{fdp.name}: {len(fdp.message_type)} messages, {len(fdp.enum_type)} enums, "
              f"{len(fdp.service)} services")
    print(f"game version {version} -> {args.out}/telemetry.desc")
