"""Urdu for the fixed words the apps get from the server (v1.7.9; Smart Field and resident app tests: not-read reasons, the meter
type, utility names stayed English in Urdu mode). The APIs send them beside the English as `*_ur` keys; a word a society typed
itself (an outage cause, a reason it added) has none, and the app shows the English."""

URDU = {
	# not-read reasons (Reading Exception Code): code and description, as install.EXCEPTION_CODES
	"Defective": "خراب",
	"Meter is faulty or not recording": "میٹر خراب ہے یا ریڈنگ ریکارڈ نہیں کر رہا",
	"Burnt": "جلا ہوا",
	"Meter is burnt": "میٹر جل گیا ہے",
	"Stuck": "رکا ہوا",
	"Dial or register is stuck": "ڈائل یا رجسٹر رکا ہوا ہے",
	"Display Off": "ڈسپلے بند",
	"Display is blank or unreadable": "ڈسپلے خالی ہے یا پڑھا نہیں جا سکتا",
	"Reversed": "الٹا چل رہا",
	"Meter runs backwards": "میٹر الٹا چل رہا ہے",
	"Tampered": "چھیڑ چھاڑ",
	"Signs of tampering; refer to revenue protection": "چھیڑ چھاڑ کے آثار؛ ریونیو پروٹیکشن کو بھیجیں",
	"No Access": "رسائی نہیں",
	"Reader couldn't reach the meter": "ریڈر میٹر تک نہیں پہنچ سکا",
	"Locked": "تالا بند",
	"Premises or meter box locked": "گھر یا میٹر باکس پر تالا ہے",
	"Meter Missing": "میٹر موجود نہیں",
	"No meter found at the premises": "جگہ پر کوئی میٹر نہیں ملا",
	"Vacant": "خالی",
	"Premises vacant and supply unused": "جگہ خالی ہے اور سپلائی استعمال نہیں ہو رہی",
	"Other": "دیگر",
	"Other reason; explain in the review note": "کوئی اور وجہ؛ جائزہ نوٹ میں وضاحت کریں",
	# meter types (Meter.meter_type)
	"Single Phase": "سنگل فیز",
	"Three Phase": "تھری فیز",
	"TOU": "ٹی او یو",
	"Net Metering": "نیٹ میٹرنگ",
	"Prepaid": "پری پیڈ",
	"Bulk / Check Meter": "بلک / چیک میٹر",
	# utilities and bill lines
	"Electricity": "بجلی",
	"Water": "پانی",
	"Gas": "گیس",
	"Maintenance": "مینٹیننس",
	"Charges": "چارجز",
	"Monthly bill": "ماہانہ بل",
}


def ur(text) -> str | None:
	"""The Urdu of a fixed server word, or None (the app then shows the English)."""
	return URDU.get((text or "").strip()) if text else None
