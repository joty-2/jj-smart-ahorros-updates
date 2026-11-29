"""Prepara un parche con Codex y aplica el parche aprobado al repositorio local."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

RAIZ = Path(__file__).resolve().parent
VERSION_ARCHIVO = 'actualizaciones_ahorros.py'
VERSION = re.compile(r"(?m)^VERSION = '([0-9]+)\.([0-9]+)\.([0-9]+)'$")
SOLICITUD_PREPARADA = re.compile(r'preparar la versión ([0-9]+\.[0-9]+\.[0-9]+) para publicar\.?', re.IGNORECASE)
PROTEGIDOS = {
    VERSION_ARCHIVO, 'assets/actualizaciones.pub', 'publicar_desde_mac.py',
    'publicar_app_mac.py', 'generar_mejora_mac.py', 'updater_independiente.py',
    'panel_propietario.py',
}
def politica_codex():
    # Seatbelt necesita leer el entorno de ejecución de Homebrew al relanzar Codex.
    # El directorio personal (incluidos los datos y la clave) queda fuera del borrador.
    hogar = Path.home()
    limites = {":root": "read", ":minimal": "read"}
    for ruta in (Path('/Users'), Path('/Volumes'), hogar, hogar.resolve()):
        limites[str(ruta)] = "deny"
    filesystem = ','.join(
        f'{json.dumps(ruta, ensure_ascii=False)}="{acceso}"' for ruta, acceso in limites.items()
    )
    return f'permissions.jj_mejoras={{extends=":workspace",filesystem={{{filesystem}}},network={{enabled=false}}}}'


def git(repo, *argumentos):
    return subprocess.run(
        ['git', '-c', 'core.hooksPath=/dev/null', '-C', str(repo), *argumentos],
        check=True, stdout=subprocess.PIPE,
    ).stdout


def main_limpia(repo):
    rama = git(repo, 'branch', '--show-current').decode().strip()
    if rama != 'main' or git(repo, 'status', '--porcelain', '--untracked-files=no'):
        raise ValueError('El publicador necesita la rama main y sus archivos guardados en Git.')
    return git(repo, 'rev-parse', 'HEAD').decode().strip()


def codex_generar(codex, borrador, solicitud):
    instruccion = (
        'Implementa la mejora indicada para JJ SMART AHORROS. El repositorio es una copia del código. '
        'Usa datos de prueba para verificar la mejora. No busques datos personales ni claves. '
        'No edites la configuración de publicación, firma, actualización ni CI. '
        'Deja los cambios en el directorio de trabajo y resume lo realizado y comprobado.\n\n'
        f'Solicitud del propietario:\n{solicitud}'
    )
    env = os.environ.copy()
    for nombre in ('GH_TOKEN', 'GITHUB_TOKEN', 'GIT_ASKPASS', 'SSH_AUTH_SOCK', 'OPENAI_API_KEY'):
        env.pop(nombre, None)
    subprocess.run(
        [str(Path(codex).resolve()), 'exec', '--strict-config', '--ignore-user-config', '--ignore-rules', '--ephemeral',
         '-c', 'default_permissions="jj_mejoras"', '-c', politica_codex(),
         '-c', 'approval_policy="never"', '-c', 'allow_login_shell=false', '--color', 'never', '-'],
        cwd=borrador, input=instruccion, text=True, check=True, env=env,
    )


def cambios_permitidos(borrador):
    git(borrador, 'add', '--all')
    archivos = git(borrador, 'diff', '--cached', '--no-renames', '--name-only', '-z').split(b'\0')
    archivos = [os.fsdecode(archivo) for archivo in archivos if archivo]
    if not archivos:
        raise ValueError('Codex terminó sin cambios para publicar.')
    for archivo in archivos:
        ruta = Path(archivo)
        if (archivo in PROTEGIDOS or ruta.parts[0].startswith('.') or
                ruta.name.startswith('.env') or ruta.suffix.lower() in {'.key', '.pem', '.db', '.sqlite', '.sqlite3'}):
            raise ValueError(f'El cambio requiere revisión fuera del publicador: {archivo}')
        destino = borrador / ruta
        if destino.is_symlink() or any(p.is_symlink() for p in destino.parents if p != borrador and borrador in p.parents):
            raise ValueError(f'El borrador contiene un enlace simbólico nuevo o modificado: {archivo}')
        if destino.is_file() and ruta.suffix == '.py':
            compile(destino.read_bytes(), archivo, 'exec', ast.PyCF_ONLY_AST)
    for linea in git(borrador, 'diff', '--cached', '--raw', '--no-abbrev').splitlines():
        if linea.startswith(b':') and any(modo in {b'120000', b'160000'} for modo in linea[1:].split()[:2]):
            raise ValueError('El borrador contiene cambios de enlaces o submódulos.')
    return archivos


def guardar_borrador(carpeta, parche, *, base, version, archivos, commit=None):
    datos = {
        'base': base, 'version': version, 'archivos': archivos,
        'sha256': hashlib.sha256(parche).hexdigest(),
    }
    if commit:
        datos['commit'] = commit
    (carpeta / 'cambios.patch').write_bytes(parche)
    (carpeta / 'borrador.json').write_text(json.dumps(datos), encoding='utf-8')
    print(f'Borrador v{version} preparado. Revisa los cambios antes de publicar.', flush=True)


def preparar_version_existente(repo, carpeta, commit, version):
    texto = (repo / VERSION_ARCHIVO).read_text(encoding='utf-8')
    actual = VERSION.search(texto)
    if actual is None or '.'.join(actual.groups()) != version:
        raise ValueError(f'La versión {version} no es la versión preparada en el repositorio.')
    publicada = subprocess.run(
        ['gh', 'api', 'repos/joty-2/jj-smart-ahorros-updates/releases/latest', '--jq', '.tag_name'],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', publicada):
        raise ValueError('No se pudo identificar la última versión de Producción.')
    if tuple(map(int, version.split('.'))) <= tuple(map(int, publicada[1:].split('.'))):
        raise ValueError(f'La última versión de Producción es {publicada}. Solo se publican versiones posteriores.')

    referencia = f'refs/tags/{publicada}^{{commit}}'
    try:
        base = git(repo, 'rev-parse', '--verify', referencia).decode().strip()
    except subprocess.CalledProcessError:
        git(repo, 'fetch', 'origin', 'tag', publicada)
        base = git(repo, 'rev-parse', '--verify', referencia).decode().strip()
    git(repo, 'merge-base', '--is-ancestor', base, commit)
    parche = git(repo, 'diff', '--binary', '--no-ext-diff', '--no-textconv', base, commit)
    if not parche:
        raise ValueError('La versión preparada no contiene cambios nuevos.')
    nombres = git(repo, 'diff', '--name-only', '-z', base, commit)
    archivos = [os.fsdecode(nombre) for nombre in nombres.split(b'\0') if nombre]
    guardar_borrador(carpeta, parche, base=base, version=version, archivos=archivos, commit=commit)


def generar(repo, carpeta, codex, solicitud):
    base = main_limpia(repo)
    preparada = SOLICITUD_PREPARADA.fullmatch(solicitud)
    if preparada:
        preparar_version_existente(repo, carpeta, base, preparada.group(1))
        return
    borrador = carpeta / 'fuente'
    git(repo, 'clone', '--quiet', '--no-local', '--no-tags', '--single-branch', '.', str(borrador))
    git(borrador, 'remote', 'remove', 'origin')
    codex_generar(codex, borrador, solicitud)
    if git(borrador, 'rev-parse', 'HEAD').decode().strip() != base:
        raise ValueError('El borrador cambió su referencia base. Vuelve a generar.')
    archivos = cambios_permitidos(borrador)

    fuente = borrador / VERSION_ARCHIVO
    texto = fuente.read_text(encoding='utf-8')
    coincidencia = VERSION.search(texto)
    if coincidencia is None:
        raise ValueError('No se encontró la versión en el código.')
    mayor, menor, parche = map(int, coincidencia.groups())
    version = f'{mayor}.{menor}.{parche + 1}'
    fuente.write_text(VERSION.sub(f"VERSION = '{version}'", texto, count=1), encoding='utf-8')
    git(borrador, 'add', '--', VERSION_ARCHIVO)
    parche_bytes = git(borrador, 'diff', '--cached', '--binary', '--no-ext-diff', '--no-textconv')
    guardar_borrador(carpeta, parche_bytes, base=base, version=version, archivos=archivos)


def integrar(repo, carpeta, hash_aprobado):
    estado = carpeta / 'borrador.json'
    datos = json.loads(estado.read_text(encoding='utf-8'))
    parche = carpeta / 'cambios.patch'
    contenido = parche.read_bytes()
    if hashlib.sha256(contenido).hexdigest() != hash_aprobado or datos['sha256'] != hash_aprobado:
        raise ValueError('El borrador cambió desde que lo revisaste. Vuelve a generar.')
    actual = main_limpia(repo)
    if 'commit' not in datos:
        if actual != datos['base']:
            raise ValueError('La rama main cambió. Vuelve a generar desde la versión actual.')
        git(repo, 'apply', '--check', '--index', str(parche))
        git(repo, 'apply', '--index', str(parche))
        try:
            git(repo, 'commit', '-m', f"Publicar mejora aprobada v{datos['version']}")
        except subprocess.CalledProcessError:
            git(repo, 'apply', '--reverse', '--index', str(parche))
            raise
        datos['commit'] = git(repo, 'rev-parse', 'HEAD').decode().strip()
        estado.write_text(json.dumps(datos), encoding='utf-8')
    elif actual != datos['commit']:
        raise ValueError('La versión aprobada ya no está en la rama main local.')
    git(repo, 'push', 'origin', f"{datos['commit']}:refs/heads/main")
    print('Código aprobado enviado a GitHub.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('accion', choices=('generar', 'integrar'))
    parser.add_argument('carpeta', type=Path)
    parser.add_argument('opcion')
    args = parser.parse_args()
    if args.accion == 'generar':
        generar(RAIZ, args.carpeta, args.opcion, sys.stdin.read().strip())
    else:
        integrar(RAIZ, args.carpeta, args.opcion)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'OPERACIÓN DETENIDA: {error}') from error
