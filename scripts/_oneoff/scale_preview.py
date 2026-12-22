"""零依赖 PNG 缩放预览（双线性），稳定名复用。"""
import sys, struct, zlib

def read_png(path):
    with open(path,'rb') as f: d=f.read()
    assert d[:8]==b'\x89PNG\r\n\x1a\n'
    pos=8; idat=b''; w=h=bd=ct=None
    while pos<len(d):
        ln=struct.unpack('>I',d[pos:pos+4])[0]; tag=d[pos+4:pos+8]; data=d[pos+8:pos+8+ln]; pos+=12+ln
        if tag==b'IHDR': w,h,bd,ct,_,_,_=struct.unpack('>IIBBBBB',data)
        elif tag==b'IDAT': idat+=data
        elif tag==b'IEND': break
    assert bd==8 and ct in (2,6), (bd,ct)
    ch=3 if ct==2 else 4
    raw=zlib.decompress(idat); stride=w*ch; rows=[]; prev=bytearray(stride); p=0
    for y in range(h):
        ft=raw[p]; p+=1; line=bytearray(raw[p:p+stride]); p+=stride
        for i in range(stride):
            a=line[i-ch] if i>=ch else 0; b=prev[i]; c=prev[i-ch] if i>=ch else 0
            if ft==1: line[i]=(line[i]+a)&255
            elif ft==2: line[i]=(line[i]+b)&255
            elif ft==3: line[i]=(line[i]+((a+b)//2))&255
            elif ft==4:
                pp=a+b-c; pa=abs(pp-a); pb=abs(pp-b); pc=abs(pp-c)
                pr=a if pa<=pb and pa<=pc else (b if pb<=pc else c)
                line[i]=(line[i]+pr)&255
        rows.append(bytes(line)); prev=line
    return w,h,ch,rows

def write_png(path,w,h,ch,rows):
    raw=b''.join(b'\x00'+r for r in rows)
    def ck(t,d): return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
    ct=2 if ch==3 else 6
    out=b'\x89PNG\r\n\x1a\n'+ck(b'IHDR',struct.pack('>IIBBBBB',w,h,8,ct,0,0,0))+ck(b'IDAT',zlib.compress(raw,9))+ck(b'IEND',b'')
    with open(path,'wb') as f:
        f.write(out)

def scale(src,dst,target_w):
    w,h,ch,rows=read_png(src); th=max(1,round(h*target_w/w))
    out=[]
    for y in range(th):
        sy=(y+0.5)*h/th-0.5; y0=max(0,int(sy)); y1=min(h-1,y0+1); fy=sy-y0
        row=bytearray()
        for x in range(target_w):
            sx=(x+0.5)*w/target_w-0.5; x0=max(0,int(sx)); x1=min(w-1,x0+1); fx=sx-x0
            for c in range(ch):
                v00=rows[y0][x0*ch+c]; v01=rows[y0][x1*ch+c]; v10=rows[y1][x0*ch+c]; v11=rows[y1][x1*ch+c]
                row.append(int((v00*(1-fx)+v01*fx)*(1-fy)+(v10*(1-fx)+v11*fx)*fy))
        out.append(bytes(row))
    write_png(dst,target_w,th,ch,out); print('wrote',dst,target_w,'x',th)

if __name__=='__main__':
    scale(sys.argv[1],sys.argv[2],int(sys.argv[3]))
