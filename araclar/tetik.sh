#!/usr/bin/env bash
# ⏱ Tetik: GitHub zamanlanmış işleri atlayabiliyor. hisse-alarm işi ayaktayken arkada 5 dk'da bir bakar, eksik kalan işi başlatır:
#   10:05–18:20  son gunici 28 dk'dan eskiyse → gunici
#   18:50–23:00  bugün kapanıştan sonra başarılı ya da süren bist-site / hareket yoksa ve son deneme 30 dk'dan eskiyse → o iş
# gh hata verirse hiçbir şey yapmaz. Git kullanmaz (izleme aynı klasörde pull/commit yapıyor). İş bitince ölür; en çok 6 saat yaşar.
# Gerekenler: GH_TOKEN, GH_REPO. Saatler TSİ (UTC+3).
{   # süslü ayraç: izleme sırasında git pull bu dosyayı değiştirse de bash baştan okuduğu hali çalıştırır
declare -A BASLATILDI                      # iş → bu süreçte son başlatma (liste gecikirse peş peşe başlatmasın)

iso() { date -u -d "@$1" +%FT%TZ; }        # gh'nin createdAt biçimi: metin olarak karşılaştırılabilir

# bak İŞ DAKİKA [EŞİK]: son çalıştırma DAKİKA'dan eskiyse başlat; EŞİK'ten sonra başarılı/süren varsa dokunma
bak() {
  local j karar sinir=$((SIMDI - $2 * 60))
  [ "${BASLATILDI[$1]:-0}" -gt "$sinir" ] && return
  j=$(timeout 60 gh run list --workflow "$1" --limit 20 --json createdAt,status,conclusion) || { echo "$SAAT $1: gh okunamadı"; return; }
  karar=$(jq -r --arg sinir "$(iso $sinir)" --arg esik "${3:-9999}" '
    if type != "array" then "belirsiz"
    elif any(.[]; .createdAt > $sinir) then "yeni"
    elif any(.[]; .createdAt >= $esik and (.status != "completed" or .conclusion == "success")) then "tamam"
    else "baslat" end' <<<"$j") || return
  [ "$karar" = baslat ] || return
  echo "$SAAT $1 eksik → başlatılıyor"
  timeout 60 gh workflow run "$1" --ref main && BASLATILDI[$1]=$SIMDI
}

SON=$(($(date +%s) + 6 * 3600))
while SIMDI=$(date +%s); [ "$SIMDI" -lt "$SON" ]; do
  read -r HGUN SAAT GUN < <(TZ=TRT-3 date -d "@$SIMDI" "+%u %H%M %F")
  if [ "$HGUN" -le 5 ] && ! grep -qs "^$GUN" tatil.txt; then
    if [ "$SAAT" -ge 1005 ] && [ "$SAAT" -le 1820 ]; then
      bak gunici.yml 28
    elif [ "$SAAT" -ge 1850 ] && [ "$SAAT" -le 2300 ]; then
      bak bist-site.yml 30 "${GUN}T15:45:00Z"      # 18:45
      bak hareket.yml 30 "${GUN}T15:40:00Z"        # 18:40: kendi zamanı 18:42, o çalışma da sayılsın
    fi
  fi
  sleep 300
done
exit
}
