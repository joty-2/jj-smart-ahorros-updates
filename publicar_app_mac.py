"""Panel de macOS que ejecuta el publicador local del propietario."""
import codecs
import hashlib
import json
import os
import shutil
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QInputDialog, QLabel, QMessageBox,
    QPlainTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

REPO_PUBLICACIONES = 'joty-2/jj-smart-ahorros-updates'


def versiones_con_paquetes(paginas):
    return [
        (version, [archivo for archivo in version.get('assets', [])
                   if archivo['name'].lower().endswith('.zip') and archivo.get('state') == 'uploaded'])
        for pagina in paginas for version in pagina
        if not version.get('draft')
    ]


def rutas_publicador_mac():
    home = Path.home()
    repo = home / 'JJ_AHORROS_PUBLICADOR'
    proyecto = home / 'Documents' / 'JJ SMART AHORROS' / 'Codigo' / '1_0_9_motor_voz_20261118_094317_751720'
    return repo, proyecto / '.venv' / 'bin' / 'python', proyecto / 'privada.key'


def puede_publicar_desde_mac():
    if sys.platform != 'darwin':
        return False
    repo, _, clave = rutas_publicador_mac()
    return (repo / '.git').exists() and clave.is_file()


class PublicarMejoraMac(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('Publicar mejora · JJ SMART AHORROS')
        self.resize(650, 480)
        self.repo, self.python, self.clave = rutas_publicador_mac()
        self.fase = ''
        self.version = ''
        self.solicitud = ''
        self.notas_publicas = ''
        self.borrador = None
        self.parche_aprobado = ''
        self.catalogo = bytearray()
        self.lector = codecs.getincrementaldecoder('utf-8')(errors='replace')

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Describe la mejora que quieres generar'))
        self.notas = QPlainTextEdit()
        self.notas.setPlaceholderText('Ejemplo: agrega un buscador de socios por nombre.')
        self.notas.setMaximumHeight(105)
        layout.addWidget(self.notas)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.registro = QPlainTextEdit()
        self.registro.setReadOnly(True)
        self.registro.document().setMaximumBlockCount(1500)
        layout.addWidget(self.registro, 1)
        botones = QDialogButtonBox(QDialogButtonBox.Close)
        self.conectar = botones.addButton('Conectar Codex', QDialogButtonBox.ActionRole)
        self.generar = botones.addButton('Generar', QDialogButtonBox.ActionRole)
        self.revisar = botones.addButton('Ver cambios', QDialogButtonBox.ActionRole)
        self.publicar = botones.addButton('Publicar', QDialogButtonBox.ActionRole)
        self.publicaciones = botones.addButton('Publicaciones', QDialogButtonBox.ActionRole)
        self.cerrar = botones.button(QDialogButtonBox.Close)
        self.cerrar.setText('Cerrar')
        self.conectar.clicked.connect(self.conectar_codex)
        self.generar.clicked.connect(self.iniciar)
        self.revisar.clicked.connect(self.ver_cambios)
        self.publicar.clicked.connect(self.confirmar_publicacion)
        self.publicaciones.clicked.connect(self.consultar_publicaciones)
        botones.rejected.connect(self.reject)
        layout.addWidget(botones)

        self.proceso = QProcess(self)
        self.proceso.setWorkingDirectory(str(self.repo))
        self.proceso.setProcessChannelMode(QProcess.MergedChannels)
        entorno = QProcessEnvironment.systemEnvironment()
        entorno.remove('_MEIPASS2')
        entorno.insert('PYINSTALLER_RESET_ENVIRONMENT', '1')
        ruta = os.pathsep.join(('/opt/homebrew/bin', '/usr/local/bin', '/usr/bin',
                               '/bin', '/usr/sbin', '/sbin', entorno.value('PATH')))
        entorno.insert('PATH', ruta)
        entorno.insert('GH_PROMPT_DISABLED', '1')
        entorno.insert('GIT_TERMINAL_PROMPT', '0')
        self.ruta_programas = ruta
        self.proceso.setProcessEnvironment(entorno)
        self.proceso.readyReadStandardOutput.connect(self.leer_registro)
        self.proceso.started.connect(self.enviar_solicitud)
        self.proceso.finished.connect(self.finalizar_fase)
        self.proceso.errorOccurred.connect(self.error_proceso)
        self.ocupado(False)

    def conectar_codex(self):
        codex = shutil.which('codex', path=self.ruta_programas)
        if codex:
            self.ocupado(True)
            self.ejecutar('conectar', codex, ['login'], 'Completa la conexión con Codex en el navegador.')
            return
        brew = shutil.which('brew', path=self.ruta_programas)
        if not brew:
            self.status.setText('Para conectar Codex, instálalo primero en esta Mac.')
            return
        if QMessageBox.question(
            self, 'Instalar Codex', '¿Instalar Codex con Homebrew en esta Mac?',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            self.ocupado(True)
            self.ejecutar('instalar', brew, ['install', '--cask', 'codex'], 'Instalando Codex…')

    def iniciar(self):
        if not self.notas.toPlainText().strip():
            self.status.setText('Escribe la mejora que quieres generar.')
            return
        if not self.clave.is_file():
            self.status.setText('No se encontró la clave local de publicación.')
            return
        if not self.python.is_file():
            self.status.setText('No se encontró el Python del proyecto en el entorno .venv.')
            return
        if not shutil.which('codex', path=self.ruta_programas):
            self.status.setText('Pulsa Conectar Codex para preparar el generador.')
            return
        self.solicitud = self.notas.toPlainText().strip()
        if self.borrador is not None:
            self.borrador.cleanup()
        self.borrador = TemporaryDirectory(prefix='jj_ahorros_mejora_')
        self.parche_aprobado = ''
        self.registro.clear()
        self.ocupado(True)
        self.ejecutar('sincronizar', '/usr/bin/git', ['pull', '--ff-only'],
                      'Buscando la versión preparada en GitHub…')

    def ocupado(self, ocupado):
        self.generar.setEnabled(not ocupado)
        self.conectar.setEnabled(not ocupado)
        self.revisar.setEnabled(not ocupado and bool(self.parche_aprobado))
        self.publicar.setEnabled(not ocupado and bool(self.parche_aprobado))
        self.publicaciones.setEnabled(not ocupado)
        self.cerrar.setEnabled(not ocupado)
        self.notas.setReadOnly(ocupado)

    def ejecutar(self, fase, programa, argumentos, estado):
        self.fase = fase
        self.lector.reset()
        self.status.setText(estado)
        canales = QProcess.SeparateChannels if fase == 'publicaciones' else QProcess.MergedChannels
        self.proceso.setProcessChannelMode(canales)
        self.proceso.start(str(programa), argumentos)

    def leer_registro(self, final=False):
        datos = bytes(self.proceso.readAllStandardOutput())
        if self.fase == 'publicaciones':
            self.catalogo.extend(datos)
            return
        salida = self.lector.decode(datos, final=final)
        if salida:
            self.registro.moveCursor(QTextCursor.End)
            self.registro.insertPlainText(salida)
            self.registro.ensureCursorVisible()

    def enviar_solicitud(self):
        if self.fase == 'generar':
            self.proceso.write(self.solicitud.encode('utf-8'))
        self.proceso.closeWriteChannel()

    def finalizar_fase(self, codigo, salida):
        self.leer_registro(final=True)
        fase = self.fase
        self.fase = ''
        if codigo or salida != QProcess.NormalExit:
            if fase == 'publicaciones':
                detalle = bytes(self.proceso.readAllStandardError()).decode('utf-8', errors='replace').strip()
                self.registro.appendPlainText(detalle or 'No se pudieron consultar las publicaciones.')
            self.status.setText('La operación se detuvo. Revisa el registro para ver el motivo.')
        elif fase == 'publicaciones':
            try:
                versiones = versiones_con_paquetes(json.loads(self.catalogo))
            except (ValueError, TypeError, KeyError, AttributeError):
                self.status.setText('GitHub devolvió una lista de publicaciones que no se pudo leer.')
            else:
                self.status.setText('Publicaciones consultadas. Los paquetes están en GitHub.')
                self.mostrar_publicaciones(versiones)
        elif fase == 'instalar':
            if shutil.which('codex', path=self.ruta_programas):
                self.conectar_codex()
                return
            self.status.setText('Homebrew terminó, pero la app no encuentra Codex.')
        elif fase == 'conectar':
            self.status.setText('Codex conectado. Escribe la mejora y pulsa Generar.')
        elif fase == 'sincronizar':
            self.ejecutar(
                'generar', self.python,
                ['-u', str(self.repo / 'generar_mejora_mac.py'), 'generar',
                 self.borrador.name, shutil.which('codex', path=self.ruta_programas)],
                'Codex está preparando la mejora en una copia del código…',
            )
            return
        elif fase == 'generar':
            try:
                datos = self.datos_borrador()
                parche = (Path(self.borrador.name) / 'cambios.patch').read_bytes()
                self.parche_aprobado = hashlib.sha256(parche).hexdigest()
                if self.parche_aprobado != datos['sha256']:
                    raise ValueError('El parche del borrador cambió.')
                self.version = datos['version']
                self.status.setText(f'Borrador {self.version} listo. Revisa los cambios antes de publicar.')
            except (OSError, ValueError, KeyError) as error:
                self.parche_aprobado = ''
                self.status.setText(str(error))
        elif fase == 'integrar':
            self.ejecutar(
                'publicar', self.python,
                ['-u', str(self.repo / 'publicar_desde_mac.py'), '--clave', str(self.clave),
                 '--version-esperada', self.version, f'--notas={self.notas_publicas}'],
                f'Compilando y publicando la versión {self.version}…',
            )
            return
        elif fase == 'publicar':
            self.status.setText(f'Versión {self.version} publicada en Producción para Mac y Windows.')
            self.parche_aprobado = ''
        self.ocupado(False)

    def consultar_publicaciones(self):
        gh = shutil.which('gh', path=self.ruta_programas)
        if not gh:
            self.status.setText('No se encontró GitHub CLI (gh) en esta Mac.')
            return
        self.catalogo.clear()
        self.ocupado(True)
        self.ejecutar(
            'publicaciones', gh,
            ['api', f'repos/{REPO_PUBLICACIONES}/releases?per_page=100', '--paginate', '--slurp'],
            'Consultando las publicaciones guardadas en GitHub…',
        )

    def mostrar_publicaciones(self, versiones):
        dialogo = QDialog(self)
        dialogo.setWindowTitle('Publicaciones guardadas en GitHub')
        dialogo.resize(720, 470)
        layout = QVBoxLayout(dialogo)
        arbol = QTreeWidget()
        arbol.setHeaderLabels(['Versión o paquete', 'Canal', 'Tamaño', 'Fecha'])
        arbol.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for version, compilados in versiones:
            etiqueta = version['tag_name']
            canal = 'Piloto' if version.get('prerelease') else 'Producción'
            fecha = (version.get('published_at') or '')[:10]
            fila = QTreeWidgetItem(arbol, [etiqueta, canal, '', fecha])
            fila.setData(0, Qt.ItemDataRole.UserRole, etiqueta)
            for paquete in compilados:
                tamano = f"{paquete['size'] / 1_000_000:,.2f} MB"
                QTreeWidgetItem(fila, [paquete['name'], '', tamano, ''])
        layout.addWidget(arbol)
        if arbol.topLevelItemCount():
            primera = arbol.topLevelItem(0)
            primera.setExpanded(True)
            arbol.setCurrentItem(primera)
        else:
            layout.addWidget(QLabel('Todavía no hay publicaciones disponibles.'))
        botones = QDialogButtonBox(QDialogButtonBox.Close)
        botones.button(QDialogButtonBox.Close).setText('Cerrar')
        abrir = botones.addButton('Abrir publicación en GitHub', QDialogButtonBox.ActionRole)
        abrir.setEnabled(bool(arbol.topLevelItemCount()))

        def abrir_publicacion():
            fila = arbol.currentItem()
            if fila is not None:
                etiqueta = (fila.parent() or fila).data(0, Qt.ItemDataRole.UserRole)
                url = f'https://github.com/{REPO_PUBLICACIONES}/releases/tag/{quote(etiqueta, safe="")}'
                QDesktopServices.openUrl(QUrl(url))

        abrir.clicked.connect(abrir_publicacion)
        botones.rejected.connect(dialogo.reject)
        layout.addWidget(botones)
        dialogo.exec()

    def datos_borrador(self):
        return json.loads((Path(self.borrador.name) / 'borrador.json').read_text(encoding='utf-8'))

    def ver_cambios(self):
        try:
            parche = (Path(self.borrador.name) / 'cambios.patch').read_bytes()
            if hashlib.sha256(parche).hexdigest() != self.parche_aprobado:
                raise ValueError('El borrador cambió. Vuelve a generar.')
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        dialogo = QDialog(self)
        dialogo.setWindowTitle(f'Cambios de la versión {self.version}')
        dialogo.resize(760, 550)
        layout = QVBoxLayout(dialogo)
        detalle = QPlainTextEdit()
        detalle.setReadOnly(True)
        detalle.setPlainText(parche.decode('utf-8', errors='replace'))
        layout.addWidget(detalle)
        botones = QDialogButtonBox(QDialogButtonBox.Close)
        botones.button(QDialogButtonBox.Close).setText('Cerrar')
        botones.rejected.connect(dialogo.reject)
        layout.addWidget(botones)
        dialogo.exec()

    def confirmar_publicacion(self):
        if not self.parche_aprobado or not self.clave.is_file():
            return
        if not shutil.which('gh', path=self.ruta_programas):
            self.status.setText('No se encontró GitHub CLI (gh) en esta Mac.')
            return
        respuesta = QMessageBox.question(
            self, 'Confirmar publicación',
            f'¿Publicar la versión {self.version} en Producción para Mac y Windows?',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if respuesta != QMessageBox.Yes:
            self.status.setText('Publicación cancelada.')
            return
        notas, aceptar = QInputDialog.getMultiLineText(
            self, 'Notas públicas', 'Escribe lo que verán los clientes:',
            self.notas_publicas or 'Mejora de JJ SMART AHORROS.',
        )
        if not aceptar:
            return
        if not notas.strip():
            self.status.setText('Escribe las notas del lanzamiento para publicar.')
            return
        self.notas_publicas = notas.strip()
        self.ocupado(True)
        self.ejecutar(
            'integrar', self.python,
            ['-u', str(self.repo / 'generar_mejora_mac.py'), 'integrar',
             self.borrador.name, self.parche_aprobado],
            'Enviando el código aprobado a GitHub…',
        )

    def error_proceso(self, error):
        if error == QProcess.FailedToStart:
            self.fase = ''
            self.status.setText(f'No se pudo iniciar el publicador. {self.proceso.errorString()}')
            self.ocupado(False)

    def reject(self):
        if not self.fase:
            super().reject()

    def closeEvent(self, evento):
        if self.fase:
            evento.ignore()
        else:
            super().closeEvent(evento)
