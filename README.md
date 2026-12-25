# تشغيل السيرفر على الـ Raspberry Pi

1. انسخ فولدر `enchanted-server` كله على الـ Pi (مثلاً في /home/pi).
2. على الـ Pi:
   ```
   cd ~/enchanted-server
   python3 -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   uvicorn server:app --host 0.0.0.0 --port 8000
   ```
3. افتح من أي جهاز على نفس الشبكة: http://<IP الـ Pi>:8000
4. على الـ Pico: عدّل `SSID` و`PASSWORD` و`SERVER` في `pico_main.py` وشغّله.

## تشغيل تلقائي مع الـ Pi
عدّل `enchanted.service` ثم:
```
sudo cp enchanted.service /etc/systemd/system/
sudo systemctl enable --now enchanted
```

## ملاحظات
- أول مرة هيحمّل موديل Whisper (small) فهيتأخر شوية.
- لو الـ Pi ضعيف، شغّل `export WHISPER_MODEL=base`.
- تسجيل الميكروفون من المتصفح بيحتاج HTTPS أو localhost. على http://IP ممكن ما يشتغلش، فاستخدم ميكروفون الـ Pico.

## موديل التفريغ الصوتي بتاعك (Whisper عربي)
اعمل فولدر اسمه `whisper_model` جوه `enchanted-server` وحط فيه:
model.safetensors, config.json, generation_config.json, processor_config.json, tokenizer.json, tokenizer_config.json
(ملف training_args.bin مش لازم). السيرفر هيستخدمه تلقائياً بدل الموديل الجاهز.
