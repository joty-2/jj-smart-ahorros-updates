"""Formularios de préstamos y abonos a capital e interés."""
import re
from datetime import date
from decimal import Decimal
from uuid import uuid4
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QLabel,QComboBox,
    QPushButton,QTableWidget,QHeaderView,QMessageBox,QAbstractItemView,QDialogButtonBox)
from ahorros_datos import centavos,dinero
from prestamos_flexibles import distribuir_pago, interes_total_prestamo, tiene_saldo_prestamo


def tabla(parent,title,headers,rows,note=''):
    d=QDialog(parent);d.setWindowTitle(title);d.resize(790,480);layout=QVBoxLayout(d)
    if note:
        label=QLabel(note);label.setWordWrap(True);layout.addWidget(label)
    t=QTableWidget(0,len(headers));t.setHorizontalHeaderLabels(headers);t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents);t.horizontalHeader().setStretchLastSection(True);t.verticalHeader().hide();layout.addWidget(t)
    parent.llenar(t,rows);b=QPushButton('Cerrar');b.clicked.connect(d.accept);layout.addWidget(b);d.exec()


def _texto_tasa(tasa):
    entero, decimales = divmod(tasa, 100)
    return f'{entero}.{decimales:02d}'.rstrip('0').rstrip('.')


def _leer_tasa(texto):
    try:
        return centavos(texto)
    except ValueError as error:
        raise ValueError('Escribe un porcentaje válido con hasta dos decimales, como 3 o 2.50.') from error


def editar_tasa_prestamos(w, Formulario):
    d = Formulario('Tasa de interés de la cooperativa', w)
    tasa = d.texto('Tasa predeterminada (%):', _texto_tasa(w.datos.tasa_prestamo()))
    d.info.setText('Esta tasa se propone al abrir un préstamo nuevo. Puedes ajustarla en cada préstamo.')
    d.buttons.button(QDialogButtonBox.Save).setText('Guardar tasa')

    def guardar():
        d.registrar(lambda: w.datos.guardar_tasa_prestamo(_leer_tasa(tasa.text())),
                    'Tasa predeterminada guardada.', w)

    d.buttons.accepted.connect(guardar)
    d.exec()


def _capital_e_interes(texto, tasa):
    texto = texto.strip()
    if re.fullmatch(r'[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?', texto):
        texto = texto.replace(',', '')
    capital = centavos(texto)
    if capital <= 0:
        raise ValueError('Escribe el capital del préstamo.')
    return capital, interes_total_prestamo(capital, tasa)


def crear_prestamo(w, Formulario):
    if not w.hay_socios():
        return

    d = Formulario('Nuevo préstamo', w)
    socio = d.socio(w.datos)
    fecha = d.fecha()
    capital = d.texto('Capital a entregar RD$:')
    tasa = d.texto('Tasa de interés único (%):', _texto_tasa(w.datos.tasa_prestamo()))
    interes = QLabel('—')
    d.form.addRow('Interés único del préstamo:', interes)
    nota = d.texto('Acuerdo / nota:')
    key = str(uuid4())
    d.info.setText('Puedes registrar abonos parciales a capital o interés por separado.')

    def mostrar_interes():
        try:
            _, monto = _capital_e_interes(capital.text(), _leer_tasa(tasa.text()))
        except ValueError:
            interes.setText('—')
        else:
            interes.setText(dinero(monto))

    def guardar():
        try:
            porcentaje = _leer_tasa(tasa.text())
            capital_centavos, interes_centavos = _capital_e_interes(capital.text(), porcentaje)
            socio_id = socio.currentData()
            fecha_iso = fecha.date().toString('yyyy-MM-dd')
            nota_texto = nota.text()
            mensaje = (
                f"Socio: {socio.currentText()}\nCapital: {dinero(capital_centavos)}\n"
                f"Interés único ({_texto_tasa(porcentaje)} %): {dinero(interes_centavos)}\n"
                f"Total inicial: {dinero(capital_centavos + interes_centavos)}\n\n"
                "¿Registrar el desembolso?"
            )
            if QMessageBox.question(d, 'Confirmar préstamo', mensaje, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return
            d.registrar(
                lambda: w.datos.prestar_interes_unico(
                    key, socio_id, fecha_iso, capital_centavos, nota_texto, tasa=porcentaje),
                'Préstamo guardado.', w,
            )
        except ValueError as error:
            QMessageBox.warning(d, 'No se registró', str(error))

    capital.textChanged.connect(mostrar_interes)
    tasa.textChanged.connect(mostrar_interes)
    d.buttons.accepted.connect(guardar)
    d.exec()


def corregir_interes(w, Formulario):
    prestamos = [p for p in w.datos.prestamos()
                 if tiene_saldo_prestamo(p)]
    if not prestamos:
        QMessageBox.information(w, 'Corregir interés', 'No hay préstamos pendientes por corregir.')
        return

    d = Formulario('Aplicar interés único a un préstamo existente', w)
    opciones = QComboBox()
    for p in prestamos:
        opciones.addItem(f"{p['nombre']} · {p['id'][:8]} · {p['fecha']}", p['id'])
    d.form.addRow('Préstamo:', opciones)
    tasa = d.texto('Nueva tasa de interés único (%):', _texto_tasa(w.datos.tasa_prestamo()))
    propuesta = None
    guardar_boton = d.buttons.button(QDialogButtonBox.Save)

    def mostrar_propuesta():
        nonlocal propuesta
        try:
            propuesta = w.datos.propuesta_interes_unico(opciones.currentData(), _leer_tasa(tasa.text()))
        except ValueError as error:
            propuesta = None
            d.info.setText(str(error))
            guardar_boton.setEnabled(False)
            return

        d.info.setText(
            f"Capital original: {dinero(propuesta['capital_original'])}\n"
            f"Capital pendiente: {dinero(propuesta['capital_pendiente'])}\n"
            f"Interés pendiente actual: {dinero(propuesta['interes_pendiente_anterior'])}\n"
            f"Nuevo interés total ({_texto_tasa(propuesta['tasa'])} %): {dinero(propuesta['interes_nuevo'])}\n"
            f"Interés ya abonado: {dinero(propuesta['interes_pagado'])}\n"
            f"Interés pendiente después del cambio: {dinero(propuesta['interes_pendiente_nuevo'])}"
        )
        guardar_boton.setEnabled(True)

    def guardar():
        if propuesta is None:
            return
        identificador = opciones.currentData()
        mensaje = d.info.text() + '\n\n¿Aplicar este cambio al préstamo seleccionado?'
        if QMessageBox.question(d, 'Confirmar cambio de interés', mensaje,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            d.registrar(
                lambda: w.datos.corregir_interes_unico(identificador, propuesta),
                'Interés corregido. Los abonos registrados se conservaron.', w,
            )

    opciones.currentIndexChanged.connect(mostrar_propuesta)
    tasa.textChanged.connect(mostrar_propuesta)
    d.buttons.accepted.connect(guardar)
    mostrar_propuesta()
    d.exec()


def registrar_pago(w, Formulario):
    prestamos = [p for p in w.datos.prestamos() if tiene_saldo_prestamo(p)]
    if not prestamos:
        QMessageBox.information(w, 'Pagos', 'No hay préstamos pendientes.')
        return

    d = Formulario('Registrar pago de préstamo', w)
    d.resize(600, 450)
    prestamo = QComboBox()
    for p in prestamos:
        prestamo.addItem(f"{p['nombre']} · {p['id'][:8]} · {p['fecha']}", p['id'])
    tipo = QComboBox()
    tipo.addItem('Solo interés', 'interes')
    tipo.addItem('Solo capital', 'capital')
    tipo.addItem('Pagar saldo completo', 'liquidar')
    d.form.addRow('Préstamo:', prestamo)
    d.form.addRow('Aplicar pago a:', tipo)
    fecha = d.fecha()
    monto = d.texto('Monto a pagar RD$:')
    nota = d.texto('Nota (opcional):')
    key = str(uuid4())
    boton_completo = QPushButton('Usar cantidad completa pendiente')
    d.form.addRow('', boton_completo)

    def saldo_actual():
        return w.datos.saldo_pago(prestamo.currentData(), fecha.date().toString('yyyy-MM-dd'))

    def texto_monto(centavos_monto):
        return f'{Decimal(centavos_monto) / 100:.2f}'

    def llenar_completo():
        try:
            monto.setText(texto_monto(saldo_actual()[tipo.currentData()]))
        except ValueError as error:
            d.info.setText(str(error))

    def vista_pago():
        saldo = saldo_actual()
        destino = tipo.currentData()
        total = saldo['capital'] + saldo['interes'] if destino == 'liquidar' else centavos(monto.text() or '0')
        return saldo, total, distribuir_pago(saldo, total, destino)

    def mostrar():
        liquidar = tipo.currentData() == 'liquidar'
        monto.setReadOnly(liquidar)
        boton_completo.setVisible(not liquidar)
        try:
            saldo, total, pago = vista_pago()
            if liquidar:
                monto.blockSignals(True)
                monto.setText(texto_monto(total))
                monto.blockSignals(False)
            d.info.setText(
                f"Interés pendiente: {dinero(saldo['interes'])}\n"
                f"Capital pendiente: {dinero(saldo['capital'])}\n\n"
                f"Este pago: {dinero(pago['interes'])} a interés y {dinero(pago['capital'])} a capital."
            )
        except ValueError as error:
            d.info.setText(str(error))

    def guardar():
        try:
            saldo, total, pago = vista_pago()
            if total <= 0:
                raise ValueError('Introduce el monto recibido.')
            interes, capital = pago['interes'], pago['capital']
            mensaje = (
                f"Pago recibido: {dinero(total)}\n\n"
                f"Interés pendiente antes del pago: {dinero(saldo['interes'])}\n"
                f"Abono a interés: {dinero(interes)}\n"
                f"Interés que queda pendiente: {dinero(saldo['interes']-interes)}\n\n"
                f"Capital antes del pago: {dinero(saldo['capital'])}\n"
                f"Abono a capital: {dinero(capital)}\n"
                f"Capital que queda pendiente: {dinero(saldo['capital']-capital)}\n\n"
                "¿Guardar este pago?"
            )
            if QMessageBox.question(d, 'Confirmar pago', mensaje, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return

            pid = prestamo.currentData()
            fecha_iso = fecha.date().toString('yyyy-MM-dd')
            nota_texto = nota.text()
            destino = tipo.currentData()
            pago_guardado = {}

            def registrar():
                pago_guardado.update(w.datos.pagar(key, pid, fecha_iso, total, nota_texto, destino))

            d.registrar(registrar, 'Pago guardado.', w)
            if d.result() == QDialog.Accepted:
                from impresion_ahorros import imprimir_recibo_prestamo
                pendiente = w.datos.saldo_pago(pid, fecha_iso)
                imprimir_recibo_prestamo(
                    w, w.datos, pid, fecha_iso, pago_guardado['interes'], pago_guardado['capital'],
                    pendiente['capital'], pendiente['interes'], nota_texto, key,
                )
        except Exception as error:
            QMessageBox.warning(d, 'Pago de préstamo', str(error))

    boton_completo.clicked.connect(llenar_completo)
    prestamo.currentIndexChanged.connect(mostrar)
    tipo.currentIndexChanged.connect(mostrar)
    fecha.dateChanged.connect(mostrar)
    monto.textChanged.connect(mostrar)
    d.buttons.accepted.connect(guardar)
    mostrar()
    d.exec()


def ver_cuotas(w):
    loans=w.datos.prestamos()
    if not loans:QMessageBox.information(w,'Cuotas','No hay préstamos registrados.');return
    d=QDialog(w);d.setWindowTitle('Cuotas y pagos registrados');d.resize(660,280);layout=QVBoxLayout(d);choice=QComboBox()
    for p in loans:
        estado = 'Pendiente' if tiene_saldo_prestamo(p) else 'Saldado'
        choice.addItem(f"{p['nombre']} · {p['id'][:8]} · {p['fecha']} · {estado}", p['id'])
    layout.addWidget(choice)
    def schedule():
        mostrar_plan(w,choice.currentData())
    def history():
        filas,pagos=w.datos.detalle_cuotas(choice.currentData())
        tabla(w,'Pagos registrados',['Fecha','Pago total','A interés','A capital','Nota'],[(p['fecha'],dinero(p['capital']+p['interes']),dinero(p['interes']),dinero(p['capital']),p['nota']) for p in pagos])
    for title,fn in (('Ver cuotas previstas y pendientes',schedule),('Ver pagos registrados',history),('Cerrar',d.accept)):
        b=QPushButton(title);b.clicked.connect(fn);layout.addWidget(b)
    d.exec()


def mostrar_plan(w,prestamo_id):
    filas,pagos=w.datos.detalle_cuotas(prestamo_id)
    if not filas:
        saldo = w.datos.saldo_pago(prestamo_id, date.today().isoformat())
        QMessageBox.information(w, 'Interés total del préstamo',
                                f"Interés total: {dinero(saldo['prestamo']['interes'])}\n"
                                f"Interés pagado: {dinero(saldo['interes_pagado'])}\n"
                                f"Interés pendiente: {dinero(saldo['interes'])}\n"
                                f"Capital pendiente: {dinero(saldo['capital'])}")
        return
    prestamo=next(p for p in w.datos.prestamos() if p['id']==prestamo_id)
    cantidad=prestamo['cuotas_previstas'];capital=prestamo['capital'];rows=[]
    for n,f,interes,pagado,estado in filas:
        sugerido=capital//cantidad+(1 if n<=capital%cantidad else 0) if n<=cantidad else 0
        rows.append((n,f,dinero(interes),dinero(pagado),dinero(sugerido),dinero(interes+sugerido),estado))
    abonado=sum(p['capital'] for p in pagos)
    tabla(w,'Cuotas de interés y capital',
        ['Cuota','Vencimiento','Interés mensual','Interés pagado','Capital sugerido','Total orientativo','Estado'],rows,
        'Capital prestado: '+dinero(capital)+' · Capital abonado: '+dinero(abonado)+' · Capital pendiente: '+dinero(prestamo['capital_pendiente'])+
        '\nEl capital sugerido divide el préstamo entre los meses elegidos, pero NO es obligatorio. El socio abona lo que pueda. Primero se cubre el interés vencido y luego el capital. Los pagos reales se consultan en «Ver pagos registrados».')
