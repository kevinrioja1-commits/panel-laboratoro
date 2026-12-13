import sys, time, numpy as np, pyvisa
SR, P = float(sys.argv[1]), int(float(sys.argv[2]))
o = pyvisa.ResourceManager().open_resource("TCPIP::10.127.105.105::hislip0")
o.timeout = 120000; o.chunk_size = 8*1024*1024
o.write(f"*CLS;:FORMat:DATA INT,16;:FORMat:BORDer LSBFirst;:ACQuire:SRATe {SR};:ACQuire:POINts {P};:TIMebase:SCALe {P/SR/10};:RUN")
o.query("*OPC?")
while int(float(o.query("CHANnel1:DATA:HEADer?").split(",")[2])) < P: time.sleep(0.2)
rd = lambda: o.query_binary_values(f"CHANnel1:DATA:VALues? 0,{P}", datatype="h", container=np.ndarray)
K = 64
def emp(prev, new):
    h = prev[-K:]; c = np.flatnonzero(new[:len(new)-K+1] == h[0])
    for k in range(1, K):
        c = c[new[c+k] == h[k]]
    return c
prev = rd(); tp = time.perf_counter()
for i in range(6):
    time.sleep(i*0.5)
    d = rd(); t = time.perf_counter()
    pos = emp(prev, d)
    av = (P - (pos[-1]+K)) if len(pos) else None
    print(f"pausa {i*0.5:.1f}s, entre lecturas {t-tp:.2f}s -> avance {av} (esperado ~{(t-tp)*SR:.0f}) {'' if av is None else f'ratio {av/((t-tp)*SR):.2f}'}")
    prev, tp = d, t
print("roll", o.query("TIMebase:ROLL:STATe?").strip(), "SR", o.query("ACQuire:SRATe?").strip(), o.query("SYSTem:ERRor:ALL?").strip())
o.close()
