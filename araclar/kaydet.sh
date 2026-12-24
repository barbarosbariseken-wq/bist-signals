#!/usr/bin/env bash
# Atılmış commit'i GitHub'a gönderir (yalnız pull + push; "git add" ve "git commit" iş dosyasında kalır).
# Başka bir iş aynı anda push ederse yeniden dener. 6 denemede de olmazsa 1 ile çıkar: iş kırmızı olur, kayıp gizli kalmaz.
# Tamamı fonksiyonda: pull bu dosyayı değiştirse bile çalışan kopya bozulmaz.
kaydet(){
  local i
  for i in 1 2 3 4 5 6; do
    # --autostash: commit'e girmeyen değişmiş dosya kaldıysa pull "unstaged changes" diye durmasın
    if git pull --rebase --autostash && git push; then return 0; fi
    git rebase --abort 2>/dev/null || true      # çakışmada yarım kalan rebase sonraki denemeyi de bozar
    echo "kaydet: $i. deneme olmadı"
    [ "$i" -lt 6 ] && sleep "${KAYDET_BEKLE:-$((RANDOM % 20 + 5))}"
  done
  echo "::error::kaydet: 6 denemede gönderilemedi, bu çalışmanın verisi saklanmadı"
  return 1
}
kaydet; exit $?
