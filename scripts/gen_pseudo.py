import os,sys
root=sys.argv[1]; out=sys.argv[2]
lines=[]
for dp,dns,fns in os.walk(root):
    rel=os.path.relpath(dp,root).replace("\\","/")
    if rel!=".":
        lines.append(f"{rel} m 0755 0 0")
    for fn in fns:
        p=os.path.join(dp,fn)
        if os.path.islink(p): continue
        r=os.path.relpath(p,root).replace("\\","/")
        try:
            with open(p,'rb') as f: head=f.read(4)
        except Exception:
            head=b''
        mode="0644"
        if r=="etc/shadow" or r.startswith("etc/dropbear/"):
            mode="0600"
        elif head==b'\x7fELF' or head[:2]==b'#!' or r.endswith(".sh"):
            mode="0755"
        lines.append(f"{r} m {mode} 0 0")
open(out,"w",newline="\n").write("\n".join(lines)+"\n")
print(len(lines),"entries")
