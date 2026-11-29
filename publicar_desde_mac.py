"""Compila una versión en GitHub Actions y publica sus paquetes firmados."""
import argparse
import ast
import base64
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from zipfile import BadZipFile, ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from updater_independiente import canon, sha256_archivo

RAIZ = Path(__file__).resolve().parent
REPO = 'joty-2/jj-smart-ahorros-updates'
FLUJO = 'build_windows.yml'
PAQUETES = {
    'windows-x86_64': ('paquete-windows', 'JJ_SMART_AHORROS_win.zip'),
    'macos-arm64': ('paquete-macos-arm64', 'JJ_SMART_AHORROS_mac_arm64.zip'),
    'macos-x86_64': ('paquete-macos-x86_64', 'JJ_SMART_AHORROS_mac_x86_64.zip'),
}


def ejecutar(*args, capturar=False):
    return subprocess.run(args, cwd=RAIZ, check=True, text=True, stdout=subprocess.PIPE if capturar else None).stdout


def github(*args, capturar=False):
    return ejecutar('gh', *args, '--repo', REPO, capturar=capturar)


def version_fuente():
    arbol = ast.parse((RAIZ / 'actualizaciones_ahorros.py').read_text(encoding='utf-8'))
    for linea in arbol.body:
        if isinstance(linea, ast.Assign) and any(
            isinstance(nombre, ast.Name) and nombre.id == 'VERSION' for nombre in linea.targets
        ):
            version = ast.literal_eval(linea.value)
            if isinstance(version, str) and re.fullmatch(r'\d+\.\d+\.\d+', version):
                return version
    raise ValueError('VERSION debe tener el formato 1.2.13.')


def preparar_etiqueta(etiqueta):
    sha = ejecutar('git', 'rev-parse', 'HEAD', capturar=True).strip()
    if ejecutar('git', 'status', '--porcelain', '--untracked-files=no', capturar=True).strip():
        raise ValueError('Guarda en un commit los cambios del proyecto antes de publicar.')
    rama_remota = ejecutar('git', 'ls-remote', 'origin', 'refs/heads/main', capturar=True).split()
    if not rama_remota or rama_remota[0] != sha:
        raise ValueError('Sube primero el commit que vas a publicar a la rama main de GitHub.')
    ref = f'refs/tags/{etiqueta}'
    remota = ejecutar('git', 'ls-remote', 'origin', ref, capturar=True).split()
    if remota:
        if remota[0] != sha:
            raise ValueError(f'La etiqueta {etiqueta} ya apunta a otro commit en GitHub.')
    else:
        ejecutar('git', 'push', 'origin', f'{sha}:{ref}')
    return sha


def esperar_compilacion(etiqueta, sha):
    limite = time.monotonic() + 180
    while time.monotonic() < limite:
        registros = json.loads(github('run', 'list', '--workflow', FLUJO, '--branch', etiqueta,
                                       '--commit', sha, '--event', 'push', '--limit', '1',
                                       '--json', 'databaseId', capturar=True))
        if registros:
            id_ejecucion = str(registros[0]['databaseId'])
            github('run', 'watch', id_ejecucion, '--exit-status')
            return id_ejecucion
        time.sleep(5)
    raise RuntimeError('GitHub no inició la compilación. Revisa Actions antes de volver a intentar.')


def comprobar_zip(paquete, plataforma):
    with ZipFile(paquete) as contenido:
        nombres = contenido.namelist()
        if plataforma.startswith('windows'):
            if nombres != ['JJ_SMART_AHORROS.exe']:
                raise ValueError(f'{paquete.name} debe contener únicamente JJ_SMART_AHORROS.exe.')
        elif 'JJ SMART AHORROS.app/Contents/Info.plist' not in nombres:
            raise ValueError(f'{paquete.name} no contiene la aplicación de macOS.')
        if contenido.testzip() is not None:
            raise ValueError(f'{paquete.name} está dañado.')


def descargar_paquete(ejecucion, artefacto, plataforma, nombre, destino):
    for intento in range(1, 4):
        print(f'Descargando {nombre} ({intento}/3)', flush=True)
        with TemporaryDirectory(dir=destino) as temporal:
            try:
                github('run', 'download', ejecucion, '--name', artefacto, '--dir', temporal)
                descarga = Path(temporal) / nombre
                comprobar_zip(descarga, plataforma)
                return descarga.rename(destino / nombre)
            except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError):
                if intento == 3:
                    raise
        time.sleep(5)


def preparar_paquetes(intento, id_ejecucion, version, canal, notas, privada, publica):
    manifiesto = {
        'app': 'JJ_SMART_AHORROS', 'version': version, 'stage': canal,
        'created': datetime.now(timezone.utc).isoformat(), 'notes': notas, 'packages': {},
    }
    archivos = []
    for plataforma, (artefacto, nombre) in PAQUETES.items():
        paquete = descargar_paquete(id_ejecucion, artefacto, plataforma, nombre, intento)
        manifiesto['packages'][plataforma] = {
            'file': nombre, 'size': paquete.stat().st_size, 'sha256': sha256_archivo(paquete),
            'arch': plataforma.split('-', 1)[1],
        }
        archivos.append(str(paquete))

    firma = privada.sign(canon(manifiesto))
    publica.verify(firma, canon(manifiesto))
    documento = {'manifest': manifiesto, 'signature': base64.b64encode(firma).decode('ascii')}
    for nombre in ('manifest.json', 'update.json'):
        ruta = intento / nombre
        ruta.write_text(json.dumps(documento, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        archivos.append(str(ruta))
    return archivos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clave', type=Path, required=True, help='Ruta local de privada.key.')
    parser.add_argument('--notas', required=True, help='Mejoras que verán los usuarios.')
    parser.add_argument('--piloto', action='store_true', help='Publica como versión preliminar.')
    parser.add_argument('--solo-preparar', action='store_true', help='Compila y firma antes de publicar.')
    parser.add_argument('--version-esperada', help='Confirma la versión mostrada antes de publicar.')
    args = parser.parse_args()

    version = version_fuente()
    if args.version_esperada is not None and args.version_esperada != version:
        raise ValueError(f'El código cambió a v{version} después de la confirmación.')
    etiqueta = f'v{version}'
    canal = 'piloto' if args.piloto else 'produccion'
    clave = args.clave.expanduser().read_bytes()
    privada = Ed25519PrivateKey.from_private_bytes(clave) if len(clave) == 32 else load_pem_private_key(clave, password=None)
    publica = Ed25519PublicKey.from_public_bytes((RAIZ / 'assets/actualizaciones.pub').read_bytes())
    comprobacion = b'JJ SMART AHORROS: comprobar clave de publicacion'
    publica.verify(privada.sign(comprobacion), comprobacion)

    repositorio = json.loads(ejecutar('gh', 'repo', 'view', REPO, '--json', 'visibility,defaultBranchRef', capturar=True))
    if repositorio['visibility'] != 'PUBLIC' or repositorio['defaultBranchRef']['name'] != 'main':
        raise ValueError('La publicación requiere el repositorio público de actualizaciones con rama main.')
    ultima = ejecutar('gh', 'api', f'repos/{REPO}/releases/latest', '--jq', '.tag_name', capturar=True).strip()
    if not re.fullmatch(r'v\d+\.\d+\.\d+', ultima):
        raise ValueError(f'No reconocí la etiqueta estable de GitHub: {ultima}')
    if tuple(map(int, version.split('.'))) <= tuple(map(int, ultima[1:].split('.'))):
        raise ValueError(f'{etiqueta} debe ser posterior a la versión estable {ultima}.')

    sha = preparar_etiqueta(etiqueta)
    id_ejecucion = esperar_compilacion(etiqueta, sha)
    archivos_args = (id_ejecucion, version, canal, args.notas, privada, publica)
    if args.solo_preparar:
        carpeta = 'PILOTO' if args.piloto else 'ESTABLE'
        destino = Path.home() / 'Desktop' / f'JJ_AHORROS_PUBLICACION_{version}_{carpeta}'
        destino.mkdir(parents=True, exist_ok=True)
        intento = Path(mkdtemp(prefix='compilacion_', dir=destino))
        preparar_paquetes(intento, *archivos_args)
        print(f'Paquetes firmados: {intento}', flush=True)
        return

    etiqueta_publicada = f'{etiqueta}-piloto' if args.piloto else etiqueta
    opciones = ('--prerelease', '--latest=false', '--target', sha) if args.piloto else ('--verify-tag', '--latest')
    with TemporaryDirectory(prefix='jj_ahorros_publicacion_') as temporal:
        archivos = preparar_paquetes(Path(temporal), *archivos_args)
        print('Paquetes firmados. Subiendo a GitHub Releases…', flush=True)
        github('release', 'create', etiqueta_publicada, *archivos, *opciones,
               '--title', f'JJ SMART AHORROS {version}', '--notes', args.notas)
    print('Publicación lista. Se eliminaron los archivos temporales de esta publicación.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'PUBLICACIÓN DETENIDA: {error}') from error
