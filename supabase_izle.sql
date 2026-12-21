-- BIST Tarama: "📌 Canlı'ya ekle" listesini alarm sunucusunun okuyabilmesi için. (Tekrar çalıştırmak zararsızdır.)
-- Supabase > SQL Editor > New query: tamamını yapıştır > Run.
-- Sunucu sadece kendi gizli anahtarıyla ve SADECE izleme listesini (hisse kodları) okuyabilir; maliyet/lot gibi diğer bilgilerine erişemez.
create or replace function public.bist_sunucu_izle(p_secret text, p_u text) returns jsonb
language plpgsql security definer set search_path = public, extensions as $$
begin
  if not exists (select 1 from sunucu_anahtar where id = 1 and hash = encode(digest(p_secret, 'sha256'), 'hex')) then
    return null;
  end if;
  return coalesce((select veri->'izle' from hesap where u = lower(p_u)), '[]'::jsonb);
end $$;
grant execute on function public.bist_sunucu_izle(text, text) to anon, authenticated;

-- Alarm sunucusu yeniden başlarsa bugünkü canlı grafiğini (fiyat izi) kaybetmesin: kendi yazdığı kaydı geri okuyabilir.
create or replace function public.bist_sunucu_kendi(p_secret text, p_u text, p_anahtar text) returns jsonb
language plpgsql security definer set search_path = public, extensions as $$
begin
  if not exists (select 1 from sunucu_anahtar where id = 1 and hash = encode(digest(p_secret, 'sha256'), 'hex')) then
    return null;
  end if;
  return (select veri from sunucu_veri where u = lower(p_u) and anahtar = p_anahtar);
end $$;
grant execute on function public.bist_sunucu_kendi(text, text, text) to anon, authenticated;
