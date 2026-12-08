# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The resident app's privacy policy (APP-19, M5), served at /resident-privacy. The same text as the app's src/lib/policy.ts:
a change there is made here too (made from it by a script, v1.8.0)."""

UPDATED = "2026-12-08"

EN = [
	('Who is responsible', [
		'Utility Smart Resident is made by SoftVerx for housing societies that use Smart UMS. Your society runs its own server, keeps your records and decides how its office uses them. SoftVerx builds and looks after the software.',
	]),
	('What the app collects', [
		'Your name and mobile number, and your PIN. The PIN is kept only as a one-way code that nobody can read, not even the office.',
		'The houses you add: the reference number and App code from the bill, or, if you sign in without the bill, the last four digits of the account holder’s CNIC, which the office checks.',
		'What you send in the app: complaints and the photos you add, the map location of a problem you report in a common area, service requests and the document photos they need, visitors’ names and mobile numbers for gate passes, facility bookings, installment requests, your ratings, and the questions you ask the bill assistant.',
		'A phone ID, the phone’s name and the app’s version, so the society can see which phones are signed in to your account, and a notification token so it can send you notices.',
	]),
	('What the app does not collect', [
		'Card and wallet details: you type them only on the payment provider’s page, never in the app.',
		'Your contacts, your location in the background (the app asks for it only while you place a problem on the map), or anything for advertising. Nothing is sold.',
	]),
	('What it is used for', [
		'To show you your bills and payments, take payments, handle your complaints and requests, send you notices, and run gate passes and bookings. Only your society’s office and the staff who handle your complaint or request see what they need for it.',
	]),
	('Who else receives it', [
		'The payment provider you choose (for example a card page, Easypaisa or JazzCash) receives the amount and the payment’s reference.',
		'Google Firebase delivers the app’s notifications; it receives the notification token and the notice.',
		'Where your society has switched on the bill assistant and you ask it something, your question and this house’s bills, readings and payments of the last 12 months go to Anthropic, whose AI (Claude) writes the answer. Your name, phone number and address are not sent.',
		'Nobody else, unless the law requires it.',
	]),
	('Keeping and deleting', [
		'You can delete your app account at any time in Profile ("Delete my app account"). This removes your app account and signs out your phones. The society keeps its billing, payment and complaint records as the law and its own rules require.',
	]),
	('Security', [
		'The app talks to your society’s server only over an encrypted connection (HTTPS). The app locks with your PIN when you leave it, and a wrong code or PIN can only be tried a few times.',
	]),
	('Questions', [
		'Ask your society’s office: its address and phone are in Help and contacts. Changes to this policy are shown here with a new date.',
	]),
]

UR = [
	('ذمہ دار کون ہے', [
		'یوٹیلیٹی اسمارٹ ریزیڈنٹ ایپ SoftVerx نے اُن ہاؤسنگ سوسائٹیوں کے لیے بنائی ہے جو Smart UMS استعمال کرتی ہیں۔ آپ کی سوسائٹی اپنا سرور چلاتی ہے، آپ کا ریکارڈ رکھتی ہے اور طے کرتی ہے کہ اس کا دفتر اسے کیسے استعمال کرے۔ SoftVerx سافٹ ویئر بناتی اور اس کی دیکھ بھال کرتی ہے۔',
	]),
	('ایپ کیا معلومات لیتی ہے', [
		'آپ کا نام، موبائل نمبر اور PIN۔ PIN صرف ایک یک طرفہ کوڈ کی صورت میں رکھا جاتا ہے جسے کوئی نہیں پڑھ سکتا، دفتر بھی نہیں۔',
		'آپ کے شامل کیے گئے گھر: بل سے ریفرنس نمبر اور ایپ کوڈ، یا بل کے بغیر سائن اِن کرنے پر کھاتہ دار کے شناختی کارڈ کے آخری چار ہندسے، جنہیں دفتر جانچتا ہے۔',
		'جو آپ ایپ میں بھیجتے ہیں: شکایات اور ان کی تصویریں، مشترکہ جگہ کے مسئلے کی نقشے پر جگہ، سروس کی درخواستیں اور ان کے کاغذات کی تصویریں، گیٹ پاس کے لیے مہمانوں کے نام اور موبائل نمبر، سہولت کی بکنگ، قسطوں کی درخواستیں، آپ کی ریٹنگ، اور بل اسسٹنٹ سے پوچھے گئے آپ کے سوال۔',
		'فون کی شناخت، فون کا نام اور ایپ کا ورژن، تاکہ سوسائٹی دیکھ سکے کہ آپ کے اکاؤنٹ میں کون سے فون سائن اِن ہیں، اور اطلاع کا ٹوکن تاکہ وہ آپ کو اطلاعات بھیج سکے۔',
	]),
	('ایپ کیا نہیں لیتی', [
		'کارڈ اور والیٹ کی تفصیل: یہ آپ صرف ادائیگی فراہم کرنے والے کے صفحے پر لکھتے ہیں، ایپ میں کبھی نہیں۔',
		'آپ کے رابطے، پس منظر میں آپ کی جگہ (ایپ جگہ صرف تب مانگتی ہے جب آپ نقشے پر مسئلہ لگاتے ہیں)، یا اشتہارات کے لیے کچھ بھی۔ کچھ بھی بیچا نہیں جاتا۔',
	]),
	('یہ کس کام آتی ہیں', [
		'آپ کو بل اور ادائیگیاں دکھانے، ادائیگی لینے، شکایات اور درخواستوں پر کام کرنے، اطلاعات بھیجنے، اور گیٹ پاس اور بکنگ چلانے کے لیے۔ صرف آپ کی سوسائٹی کا دفتر اور آپ کی شکایت یا درخواست پر کام کرنے والا عملہ وہی دیکھتا ہے جو اس کام کے لیے ضروری ہو۔',
	]),
	('اور کس کو ملتی ہیں', [
		'آپ کا چنا ہوا ادائیگی فراہم کرنے والا (مثلاً کارڈ کا صفحہ، ایزی پیسہ یا جاز کیش) رقم اور ادائیگی کا حوالہ لیتا ہے۔',
		'گوگل فائر بیس ایپ کی اطلاعات پہنچاتا ہے؛ اسے اطلاع کا ٹوکن اور اطلاع ملتی ہے۔',
		'جہاں آپ کی سوسائٹی نے بل اسسٹنٹ شروع کیا ہے اور آپ اس سے کچھ پوچھتے ہیں، وہاں آپ کا سوال اور اس گھر کے پچھلے 12 مہینوں کے بل، ریڈنگ اور ادائیگیاں اینتھروپک کو جاتی ہیں، جس کا AI (Claude) جواب لکھتا ہے۔ آپ کا نام، فون نمبر اور پتہ نہیں بھیجا جاتا۔',
		'اس کے علاوہ کسی کو نہیں، سوائے اس کے کہ قانون تقاضا کرے۔',
	]),
	('رکھنا اور ختم کرنا', [
		'آپ جب چاہیں پروفائل میں ("میرا ایپ اکاؤنٹ ختم کریں") اپنا ایپ اکاؤنٹ ختم کر سکتے ہیں۔ اس سے آپ کا ایپ اکاؤنٹ ختم اور آپ کے فون سائن آؤٹ ہو جاتے ہیں۔ سوسائٹی بلنگ، ادائیگیوں اور شکایات کا ریکارڈ قانون اور اپنے قواعد کے مطابق رکھتی ہے۔',
	]),
	('حفاظت', [
		'ایپ آپ کی سوسائٹی کے سرور سے صرف محفوظ (HTTPS) رابطے پر بات کرتی ہے۔ ایپ چھوڑنے پر وہ آپ کے PIN سے بند ہو جاتی ہے، اور غلط کوڈ یا PIN صرف چند بار آزمایا جا سکتا ہے۔',
	]),
	('سوالات', [
		'اپنی سوسائٹی کے دفتر سے پوچھیں: اس کا پتہ اور فون "مدد اور رابطے" میں ہے۔ اس پالیسی میں تبدیلی نئی تاریخ کے ساتھ یہاں دکھائی جاتی ہے۔',
	]),
]
