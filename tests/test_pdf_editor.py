from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from reportlab.pdfgen import canvas

from src.pdf_editor import (
    detect_ticket_template,
    edit_pdf,
    edit_ticket_fields,
    inspect_ticket_fields,
    parse_page_order,
)


ROOT = Path(__file__).resolve().parents[1]


def sample_pdf(pages=3):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=300)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_parse_order():
    assert parse_page_order("3, 1", 3) == [2, 0]


def test_edit_reorders_deletes_and_rotates():
    result = edit_pdf(sample_pdf(), [2, 0], {2: 90, 0: 90})
    reader = PdfReader(BytesIO(result))
    assert len(reader.pages) == 2
    assert reader.pages[0].rotation == 90


def sample_ticket_pdf():
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(340.157, 623.622))
    for line, y in [
        ("Lunes, 31 De Agosto", 560), ("2026 / 21:00 Hrs", 548),
        ("Estadio Nacional", 520), ("Sector PLATINUM LATERAL Fila 78 Asiento 19", 390),
        ("Categoría: PRE-VENTA IBK Sector", 365),
        ("Evento: MAROON 5 EN LIMA CONCERTS", 280),
        ("Produce: PRODUCTORA DE PRUEBA SAC", 255),
        ("Precio: S/ 150.00", 230),
        ("RUC: 20123456789", 210),
    ]:
        pdf.drawString(20, y, line)
    pdf.save()
    return output.getvalue()


def test_ticket_fields_are_detected_and_replaced():
    source = sample_ticket_pdf()
    detected = inspect_ticket_fields(source)
    assert detected["row"] == "78"
    assert detected["seat"] == "19"
    assert detected["ticket_type"] == "PLATINUM LATERAL"
    assert detected["category"] == "PRE-VENTA IBK"
    assert detected["producer"] == "PRODUCTORA DE PRUEBA SAC"
    assert detected["price"] == "S/ 150.00"
    assert detected["ruc"] == "20123456789"
    result = edit_ticket_fields(
        source,
        {
            **detected,
            "row": "12",
            "seat": "34",
            "price": "S/ 175.00",
            "qr_number": "98765",
            "qr_code": "1234567890123456",
        },
    )
    reader = PdfReader(BytesIO(result))
    text = reader.pages[0].extract_text()
    assert len(reader.pages) == 1
    assert "98765" in text
    assert "1234567890123456" in text


def test_ticket_event_image_can_be_replaced():
    from PIL import Image

    image_data = BytesIO()
    Image.new("RGBA", (400, 200), (255, 255, 255, 255)).save(image_data, format="PNG")
    source = sample_ticket_pdf()
    detected = inspect_ticket_fields(source)
    result = edit_ticket_fields(source, detected, event_image=image_data.getvalue())
    assert len(PdfReader(BytesIO(result)).pages) == 1


def test_default_template_contains_bacilos_data():
    detected = inspect_ticket_fields((ROOT / "assets" / "plantilla-teleticket.pdf").read_bytes())
    assert detected == {
        "day": "Viernes",
        "date": "18 De Septiembre",
        "time": "2026 / 20:30",
        "location": "MULTIESPACIO COSTA 21",
        "event": "BACILOS EN LIMA",
        "producer": "CONCERTS SPORTS AEI10 S.A.C",
        "price": "S/ 0.00",
        "ruc": "20613825607",
        "ticket_type": "VIP CMR",
        "row": "",
        "seat": "",
        "category": "CORTESIA",
    }


def test_teleticket_upper_qr_number_is_manual_and_optional():
    source = (ROOT / "assets" / "plantilla-teleticket.pdf").read_bytes()
    detected = inspect_ticket_fields(source)

    without_upper_number = edit_ticket_fields(
        source,
        {**detected, "qr_number": "", "qr_code": "1234567890123456"},
    )
    without_number_text = PdfReader(BytesIO(without_upper_number)).pages[0].extract_text()
    assert "1234567890123456" in without_number_text

    with_upper_number = edit_ticket_fields(
        source,
        {**detected, "qr_number": "54321", "qr_code": "1234567890123456"},
    )
    with_number_text = PdfReader(BytesIO(with_upper_number)).pages[0].extract_text()
    assert "54321" in with_number_text


def test_ticketmaster_template_is_detected_and_editable():
    source = (ROOT / "assets" / "plantilla-ticketmaster.pdf").read_bytes()
    assert detect_ticket_template(source) == "ticketmaster"
    detected = inspect_ticket_fields(source)
    assert detected == {
        "day": "Domingo",
        "date": "28/06/2026",
        "time": "20:00HS",
        "location": "PARQUE DE LA EXPOSICION",
        "event": "MAGNETO REGRESA",
        "producer": "TOP ENTERTAINMENT SAC",
        "price": "S/. 0.00",
        "ruc": "20614657627",
        "ticket_type": "VIP B",
        "row": "7",
        "seat": "74",
        "category": "CORTESIA",
        "address": "Av. 28 de Julio, Lima s/n, Lima",
        "admission_type": "VIP",
        "door": "",
        "service_charge": "S/. 0.00",
        "total_price": "S/. 0.00",
        "producer_address": "Velasco Astete 1243 San Borja",
    }
    result = edit_ticket_fields(
        source,
        {
            **detected,
            "event": "EVENTO DE PRUEBA",
            "location": "RECINTO DE PRUEBA",
            "address": "Av. Prueba 123, Lima",
            "admission_type": "INGRESO GENERAL",
            "ticket_type": "PLATINUM",
            "row": "12",
            "seat": "34",
            "category": "TARIFA ESPECIAL",
            "door": "PUERTA 2",
            "price": "S/. 120.00",
            "service_charge": "S/. 18.00",
            "total_price": "S/. 138.00",
            "producer": "PRODUCTORA DE PRUEBA SAC",
            "ruc": "20999999991",
            "producer_address": "Av. Productor 456, Lima",
            "qr_number": "12345678",
            "qr_code": "98765432109876",
            "purchase_number": "87654321",
            "ticket_number": "12348765",
        },
    )
    text = PdfReader(BytesIO(result)).pages[0].extract_text()
    assert "EVENTO DE PRUEBA" in text
    assert "Fila: 12 - Asiento: 34" in text
    assert "RECINTO DE PRUEBA" in text
    assert "Av. Prueba 123, Lima" in text
    assert "INGRESO GENERAL" in text
    assert "TARIFA ESPECIAL" in text
    assert "PUERTA 2" in text
    assert "S/. 120.00" in text
    assert "S/. 18.00" in text
    assert "S/. 138.00" in text
    assert "PRODUCTORA DE PRUEBA SAC" in text
    assert "20999999991" in text
    assert "Av. Productor 456, Lima" in text
    assert "87654321" in text
    assert "12348765" in text
    assert "98765432109876" in text


def test_joinnus_template_is_detected_and_fully_editable():
    source = (ROOT / "assets" / "plantilla-joinnus.pdf").read_bytes()
    assert detect_ticket_template(source) == "joinnus"
    detected = inspect_ticket_fields(source)
    assert detected == {
        "day": "Sáb",
        "date": "31 de oct, 2026",
        "time": "09:00 PM",
        "location": "CC Huayllabamba",
        "address": "AV. ALFREDO MENDIOLA 3301",
        "event": "Hallowtrick con el Dominio",
        "producer": "SOSA ORTIZ ANDDY ALONSO",
        "ruc": "10738696030",
        "price": "CORTESÍA",
        "ticket_type": "GENERAL",
        "row": "",
        "seat": "",
        "category": "",
        "attendee_name": "Luis Enrique Peña Flores",
        "attendee_dni": "74711061",
        "transaction": "849B6AFD4FBA08FC441E",
        "purchase_date": "23/10/2026 - 07:25:09 AM",
        "purchase_number": "36132649",
    }

    from PIL import Image

    qr_data = BytesIO()
    qr = Image.new("1", (290, 290), 1)
    for x in range(20, 270, 20):
        for y in range(20, 270, 20):
            if (x // 20 + y // 20) % 3 == 0:
                for xx in range(x, min(x + 12, 290)):
                    for yy in range(y, min(y + 12, 290)):
                        qr.putpixel((xx, yy), 0)
    qr.save(qr_data, format="PNG")

    result = edit_ticket_fields(
        source,
        {
            **detected,
            "event": "NUEVO FESTIVAL DE PRUEBA",
            "day": "Sábado",
            "date": "29 de mayo, 2027",
            "time": "03:00 PM",
            "location": "ESTADIO SAN MARCOS",
            "address": "Av. Universitaria 1801, Lima",
            "producer": "PRODUCTORA NUEVA SAC",
            "ruc": "20999999991",
            "price": "S/ 150.00",
            "ticket_type": "VIP",
            "row": "12",
            "seat": "34",
            "attendee_name": "ASISTENTE DE PRUEBA",
            "attendee_dni": "12345678",
            "transaction": "TRANSACCION123",
            "purchase_date": "30/10/2026 - 12:00 PM",
            "purchase_number": "99887766",
            "qr_number": "12345",
            "qr_code": "1234567890123456",
        },
        reconstructed_qr=qr_data.getvalue(),
    )
    text = PdfReader(BytesIO(result)).pages[0].extract_text()
    for expected in (
        "NUEVO FESTIVAL DE PRUEBA", "ESTADIO SAN MARCOS", "PRODUCTORA NUEVA SAC",
        "20999999991", "S/ 150.00", "VIP", "Fila", "12", "Asiento", "34",
        "ASISTENTE DE PRUEBA", "12345678", "TRANSACCION123", "99887766",
    ):
        assert expected in text
