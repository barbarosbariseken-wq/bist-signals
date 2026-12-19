-- BIST Tarama: Telegram alarmının (GitHub) senin hesabına özel bilgi yazması için. (Tekrar çalıştırmak zararsızdır.)
-- Supabase > SQL Editor > New query: tamamını yapıştır > Run.
-- Alarm sunucusu kendi gizli anahtarıyla yazar (anahtarın sadece SHA-256 izi saklanır); sen siteye giriş yapınca okursun.
-- Başkası okuyamaz: okumak için senin oturumun gerekir.

create table if not exists public.sunucu_anahtar (
  id int primary key default 1 check (id = 1),
  hash text not null
);
create table if not exists public.sunucu_veri (
  u text not null references public.hesap(u) on delete cascade,
  anahtar text not null,
  veri jsonb not null,
  guncel timestamptz not null default now(),
  primary key (u, anahtar)
);
alter table public.sunucu_anahtar enable row level security;
alter table public.sunucu_veri enable row level security;
revoke all on public.sunucu_anahtar from anon, authenticated;
revoke all on public.sunucu_veri from anon, authenticated;

-- İlk çağrıda alarm sunucusunun anahtarını kaydeder; sonra sadece aynı anahtarı kabul eder.
create or replace function public.bist_sunucu_kaydol(p_secret text) returns boolean
language plpgsql security definer set search_path = public, extensions as $$
declare h text := encode(digest(p_secret, 'sha256'), 'hex');
begin
  if length(p_secret) < 32 then return false; end if;
  insert into sunucu_anahtar(id, hash) values (1, h) on conflict (id) do nothing;
  return exists (select 1 from sunucu_anahtar where id = 1 and hash = h);
end $$;

create or replace function public.bist_sunucu_yaz(p_secret text, p_u text, p_anahtar text, p_veri jsonb) returns boolean
language plpgsql security definer set search_path = public, extensions as $$
begin
  if not exists (select 1 from sunucu_anahtar where id = 1 and hash = encode(digest(p_secret, 'sha256'), 'hex')) then
    return false;
  end if;
  if not exists (select 1 from hesap where u = lower(p_u)) or pg_column_size(p_veri) > 500000 then return false; end if;
  insert into sunucu_veri(u, anahtar, veri, guncel) values (lower(p_u), p_anahtar, p_veri, now())
    on conflict (u, anahtar) do update set veri = excluded.veri, guncel = now();
  return true;
end $$;

create or replace function public.bist_sunucu_oku(p_token text) returns json
language plpgsql security definer set search_path = public, extensions as $$
declare uu text;
begin
  select u into uu from oturum where token_hash = encode(digest(p_token, 'sha256'), 'hex');
  if uu is null then return json_build_object('hata', 'oturum'); end if;
  return coalesce((select json_object_agg(anahtar, json_build_object('veri', veri, 'guncel', guncel))
                   from sunucu_veri where u = uu), '{}'::json);
end $$;

grant execute on function public.bist_sunucu_kaydol(text), public.bist_sunucu_yaz(text, text, text, jsonb),
  public.bist_sunucu_oku(text) to anon, authenticated;
