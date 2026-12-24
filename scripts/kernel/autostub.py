#!/usr/bin/env python3
"""autostub.py - turn link errors into weak stubs.

Reads a kernel build log, extracts every unresolved symbol reported by the
linker / modpost, and appends "__weak int sym() { return 0; }" definitions to
cpko_stub.c.  Prints the number of new stubs added (0 = nothing left to do).
"""
import re
import sys

PATTERNS = [
    # arm-linux-gnueabi-ld: drivers/built-in.o: in function `foo':
    # drivers/...c:12: undefined reference to `bar'
    re.compile(r"undefined reference to [`'\"]([A-Za-z_][A-Za-z0-9_]*)[`'\"]"),
    # modpost: ERROR: "bar" [vmlinux] undefined!
    re.compile(r'ERROR: "([A-Za-z_][A-Za-z0-9_]*)" \[[^\]]+\] undefined!'),
    # ld: ...: undefined symbol: bar
    re.compile(r"undefined symbol: ([A-Za-z_][A-Za-z0-9_]*)"),
]

IGNORE = {
    # never stub things that belong to the toolchain/libgcc
    "_aeabi_unwind_cpp_pr0", "_aeabi_unwind_cpp_pr1", "__aeabi_unwind_cpp_pr0",
    "__aeabi_unwind_cpp_pr1", "__gnu_mcount_nc", "__gnu_thumb1_case_uqi",
}


def main():
    log, stub = sys.argv[1], sys.argv[2]
    text = open(log, "r", errors="replace").read()
    names = set()
    for pat in PATTERNS:
        for m in pat.finditer(text):
            names.add(m.group(1))
    names -= IGNORE

    have = set(re.findall(r"^STUB\(([A-Za-z_][A-Za-z0-9_]*)\)", open(stub).read(), re.M))
    new = sorted(names - have)
    if new:
        with open(stub, "a") as f:
            f.write("\n/* --- auto-generated from link errors --- */\n")
            for n in new:
                f.write("STUB(%s)\n" % n)
        print("autostub: added %d stub(s): %s" % (len(new), " ".join(new)))
    else:
        print("autostub: no new undefined symbols")
    print("autostub-count=%d" % len(new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
