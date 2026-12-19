-- BIST Tarama: hesaplar ve cihazlar arası eşitleme.
-- Supabase > SQL Editor > New query: bu dosyanın tamamını yapıştır > Run. (Tekrar çalıştırmak zararsızdır.)
-- Güvenlik: tablolara dışarıdan doğrudan erişim YOK (RLS açık, kural yok). Site sadece aşağıdaki fonksiyonları çağırabilir.
-- Şifreler bcrypt ile saklanır (açık metin yok). Oturum anahtarlarının da sadece SHA-256 izi saklanır.

create extension if not exists pgcrypto with schema extensions;

create table if not exists public.hesap (
  u text primary key,
  pw text not null,
  veri jsonb not null default '{}'::jsonb,
  guncel bigint not null default 0,
  olusturma timestamptz not null default now()
);
create table if not exists public.oturum (
  token_hash text primary key,
  u text not null references public.hesap(u) on delete cascade,
  son timestamptz not null default now()
);
alter table public.hesap enable row level security;
alter table public.oturum enable row level security;
revoke all on public.hesap from anon, authenticated;
revoke all on public.oturum from anon, authenticated;

create or replace function public.bist_yeni_oturum(p_u text) returns text
language plpgsql security definer set search_path = public, extensions as $$
declare t text := encode(gen_random_bytes(32), 'hex');
begin
  insert into oturum(token_hash, u) values (encode(digest(t, 'sha256'), 'hex'), p_u);
  delete from oturum where son < now() - interval '180 days';
  return t;
end $$;
revoke all on function public.bist_yeni_oturum(text) from public, anon, authenticated;

create or replace function public.bist_kayit(p_u text, p_p text) returns json
language plpgsql security definer set search_path = public, extensions as $$
declare uu text := lower(trim(p_u));
begin
  if uu !~ '^[a-z0-9._-]{3,40}$' then return json_build_object('hata', 'ad'); end if;
  if length(p_p) < 6 or length(p_p) > 200 then return json_build_object('hata', 'kisa'); end if;
  if exists (select 1 from hesap where u = uu) then return json_build_object('hata', 'var'); end if;
  insert into hesap(u, pw) values (uu, crypt(p_p, gen_salt('bf', 10)));
  return json_build_object('u', uu, 'token', bist_yeni_oturum(uu), 'veri', '{}'::jsonb, 'guncel', 0);
end $$;

create or replace function public.bist_giris(p_u text, p_p text) returns json
language plpgsql security definer set search_path = public, extensions as $$
declare uu text := lower(trim(p_u)); h hesap;
begin
  select * into h from hesap where u = uu;
  if not found then return json_build_object('hata', 'yok'); end if;
  if h.pw <> crypt(p_p, h.pw) then
    perform pg_sleep(0.5);
    return json_build_object('hata', 'sifre');
  end if;
  return json_build_object('u', h.u, 'token', bist_yeni_oturum(h.u), 'veri', h.veri, 'guncel', h.guncel);
end $$;

create or replace function public.bist_oku(p_token text) returns json
language plpgsql security definer set search_path = public, extensions as $$
declare o oturum; h hesap;
begin
  update oturum set son = now() where token_hash = encode(digest(p_token, 'sha256'), 'hex') returning * into o;
  if not found then return json_build_object('hata', 'oturum'); end if;
  select * into h from hesap where u = o.u;
  return json_build_object('u', h.u, 'veri', h.veri, 'guncel', h.guncel);
end $$;

-- Yazma: sadece gelen kayıt sunucudakinden YENİYSE kabul edilir (eski bir cihaz yenisinin üstüne yazamaz).
create or replace function public.bist_yaz(p_token text, p_veri jsonb, p_guncel bigint) returns json
language plpgsql security definer set search_path = public, extensions as $$
declare o oturum; g bigint;
begin
  select * into o from oturum where token_hash = encode(digest(p_token, 'sha256'), 'hex');
  if not found then return json_build_object('hata', 'oturum'); end if;
  if pg_column_size(p_veri) > 1000000 then return json_build_object('hata', 'buyuk'); end if;
  update hesap set veri = p_veri, guncel = p_guncel where u = o.u and guncel < p_guncel returning guncel into g;
  if g is null then
    select guncel into g from hesap where u = o.u;
    return json_build_object('kabul', false, 'guncel', g);
  end if;
  return json_build_object('kabul', true, 'guncel', g);
end $$;

create or replace function public.bist_cikis(p_token text) returns void
language sql security definer set search_path = public, extensions as $$
  delete from oturum where token_hash = encode(digest(p_token, 'sha256'), 'hex');
$$;

grant execute on function public.bist_kayit(text, text), public.bist_giris(text, text), public.bist_oku(text),
  public.bist_yaz(text, jsonb, bigint), public.bist_cikis(text) to anon, authenticated;
