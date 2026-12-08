-- Tabla donde la versión web guarda tus datos (objetivos, plan y posiciones).
-- Pégalo entero en Supabase → SQL Editor → New query y pulsa "Run". Solo hay que hacerlo una vez.

create table if not exists public.datos_usuario (
  user_id     uuid        not null references auth.users (id) on delete cascade,
  clave       text        not null check (clave in ('objetivos', 'plan', 'posiciones')),
  contenido   jsonb,
  actualizado timestamptz not null default now(),
  primary key (user_id, clave)
);

-- Seguridad: cada usuario solo puede ver y cambiar sus propias filas.
alter table public.datos_usuario enable row level security;

drop policy if exists "leer mis datos" on public.datos_usuario;
create policy "leer mis datos" on public.datos_usuario
  for select to authenticated using ((select auth.uid()) = user_id);

drop policy if exists "crear mis datos" on public.datos_usuario;
create policy "crear mis datos" on public.datos_usuario
  for insert to authenticated with check ((select auth.uid()) = user_id);

drop policy if exists "cambiar mis datos" on public.datos_usuario;
create policy "cambiar mis datos" on public.datos_usuario
  for update to authenticated using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
