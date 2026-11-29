# ตั้งค่าแจ้งเตือน LINE (LINE Messaging API)

ระบบ Nimbus ส่ง **push message** ไปหา LINE ของเรา 1 คน (ไม่ต้องใช้ webhook) เมื่อ:
เตือนฝนล่วงหน้า (risk ≥ 60), สั่งปิดหลังคา, ฝนหยุดแล้วเปิดกลับ, ผ้าแห้งแล้ว, โหมด Manual แต่ฝนกำลังมา
ข้อความใช้ `line_message_th` จาก Gemini ถ้ามี + แนบภาพที่วิเคราะห์แล้ว (ต้องเปิด tunnel HTTPS)

> หน้าเว็บของ LINE อาจเปลี่ยนชื่อปุ่มเล็กน้อย ถ้าไม่ตรงให้หาคำว่า *Messaging API* / *Channel access token* / *Your user ID*

## ขั้นที่ 1 — สร้าง LINE Official Account (OA)
1. เปิด https://developers.line.biz/console/ → **Log in with LINE** (ใช้บัญชี LINE ส่วนตัว)
2. ครั้งแรกจะให้ตั้งชื่อ developer + อีเมล → ยอมรับเงื่อนไข
3. กด **Create a new provider** → ตั้งชื่อเช่น `Nimbus Pro` → Create
4. ในหน้า provider กด **Create a Messaging API channel**
   - LINE จะพาไปสร้าง **LINE Official Account** ก่อน (ปุ่ม *Create a LINE Official Account*)
   - กรอก: ชื่อบัญชี `Nimbus Pro`, อีเมล, ประเทศ **Thailand**, หมวดหมู่ธุรกิจเลือกอะไรก็ได้ (เช่น *Education*) → ยืนยัน
5. เข้า **LINE Official Account Manager** (https://manager.line.biz) → เลือกบัญชี `Nimbus Pro`
   → **Settings (ตั้งค่า)** → **Messaging API** → กด **Enable Messaging API** → เลือก provider `Nimbus Pro` → OK

## ขั้นที่ 2 — เอา Channel access token
1. กลับไปที่ https://developers.line.biz/console/ → provider `Nimbus Pro` → channel `Nimbus Pro`
2. แท็บ **Messaging API** → เลื่อนลงล่างสุด **Channel access token (long-lived)** → กด **Issue**
3. คัดลอกข้อความยาว ๆ ที่ได้ (นี่คือ **token** — ห้ามแชร์หรือ commit ขึ้น GitHub)

## ขั้นที่ 3 — เอา User ID ของเรา
1. แท็บ **Basic settings** → เลื่อนลงหา **Your user ID**
2. คัดลอก (ขึ้นต้นด้วย `U` ตามด้วยตัวอักษร/ตัวเลข 32 ตัว)

## ขั้นที่ 4 — เพิ่มเพื่อนกับ OA (สำคัญ ไม่งั้นส่งไม่ถึง)
1. แท็บ **Messaging API** → มี **QR code** → สแกนด้วย LINE ในมือถือ → **Add friend**
2. (แนะนำ) ใน LINE OA Manager → **Response settings / การตอบกลับ** → ปิด *Auto-response* และ *Greeting message*
   เพื่อไม่ให้ OA ตอบข้อความอัตโนมัติแปลก ๆ

## ขั้นที่ 5 — ใส่ค่าในเครื่อง server
เปิดไฟล์ `nimbus-backend/.env` แล้วแก้ 2 บรรทัด (ไฟล์นี้ไม่ขึ้น GitHub):
```
LINE_CHANNEL_TOKEN=<token จากขั้นที่ 2>
LINE_TO=<user ID จากขั้นที่ 3>
```
แล้วรีสตาร์ท backend:
```
cd nimbus-backend
docker compose up -d backend
```

## ขั้นที่ 6 — ทดสอบ
```
docker compose exec backend python -c "from app import line; print(line.push('ทดสอบจาก Nimbus Pro ☁'))"
```
ได้ `True` + มีข้อความเด้งใน LINE = ใช้ได้ ✅

## ข้อจำกัด
- แพ็กเกจฟรีของ LINE OA (ไทย) ส่งได้จำนวนจำกัดต่อเดือน (ประมาณ 300 ข้อความ) — ระบบมี cooldown 15 นาทีอยู่แล้ว
  ถ้าเดโมบ่อย ๆ ให้ปิด LINE ชั่วคราวโดยลบค่า `LINE_TO` ออก
- ภาพใน LINE ต้องเป็นลิงก์ HTTPS ที่เข้าถึงได้จากภายนอก → ต้องรัน `scripts/start_tunnel.ps1` ก่อน
  (สคริปต์ใส่ `PUBLIC_BASE_URL` ให้เอง) ถ้าไม่มี tunnel จะส่งเฉพาะข้อความ
