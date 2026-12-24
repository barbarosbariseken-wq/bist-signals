import json, numpy as np, pandas as pd, yfinance as yf
S=[x["s"] for x in json.load(open("docs/data.json",encoding="utf-8"))["stocks"]]+["XU100"]
A={}
for i in range(0,len(S),80):
    df=yf.download([s+".IS" for s in S[i:i+80]],period="5y",interval="1d",group_by="ticker",auto_adjust=True,progress=False,threads=True)
    for s in S[i:i+80]:
        try:
            x=df[s+".IS"].dropna(subset=["Close"])
            if len(x)>60: A[s]=x[["Open","High","Low","Close","Volume"]]
        except Exception as e: print(s,repr(e)[:60])
gun=sorted(set().union(*[set(x.index) for x in A.values()])); K=sorted(A); M=np.full((5,len(gun),len(K)),np.nan,np.float32); ix={g:i for i,g in enumerate(gun)}
for j,s in enumerate(K):
    r=[ix[g] for g in A[s].index]
    for k,c in enumerate(["Open","High","Low","Close","Volume"]): M[k,r,j]=A[s][c].to_numpy()
np.savez_compressed("gunluk.npz",M=M,g=np.array([str(g.date()) for g in gun]),s=np.array(K)); print(M.shape,gun[0],gun[-1])
# BofA beslemesi buradan (GitHub'dan) okunuyor mu?
import requests, bofa_ajan
try:
    r=requests.get(bofa_ajan.KAYNAK,timeout=20,headers={"User-Agent":"Mozilla/5.0 (kisisel BIST takip botu)"}); print("besleme",r.status_code,len(r.text)); L=bofa_ajan.ayikla(r.text,set(K)); print({g:(len(v["al"]),len(v["sat"])) for g,v in L.items()}); print(L.get("2026-12-24"))
except Exception as e: print("besleme hatası",repr(e)[:200])
