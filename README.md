# Maika AI

Custom integration **độc lập** cho loa thông minh MAIKA trên Home
Assistant, phục vụ hệ thống TÙNG BÁCH HOME. Đây là repository riêng của
dự án, mã gốc tự viết — không phải bản fork và không chép mã của dự án
khác. Hai repository cộng đồng chỉ được nghiên cứu ở mức tài liệu/giao
thức để đối chiếu tính năng (ghi nhận ở cuối trang).

- Domain: `maika_ai`
- Sidebar dự kiến: **LOA MAIKA**
- Phiên bản hiện tại: `0.8.0-beta.1` (GĐ01 audit + GĐ02 core stability, PASS OFFLINE 99/99; gồm vá câu nói thật của 0.7.1-alpha. 0.7.0-alpha đã cài/kiểm chứng panel trên HA thật 2026-12-18; 0.8.0-beta.1 chưa push/chưa cài, chờ duyệt nghiệm thu giọng nói thật)
- Trước đây: **TÙNG BÁCH MAIKA**, domain `tung_bach_maika`. Từ
  0.4.0-alpha integration đổi tên thành **Maika AI**, domain
  `maika_ai` theo yêu cầu của chủ dự án (2026-12-17). Repository
  GitHub giữ nguyên `tungbom56/tung-bach-maika`.
- Repository chính thức của chủ dự án:
  https://github.com/tungbom56/tung-bach-maika
  (public; mã đã push lên branch `main`)

## Trạng thái — đọc trước khi cài

> **Gate 1 đã PASS ngày 2026-12-17 trên loa thật của chủ dự án**: entry
> nhận diện 1 loa, online, tên gọi “Loa phòng khách”, model MK100B,
> firmware 2.64. Nguyên nhân MAIKA Direct báo 0 loa cũng đã rõ một phần:
> type thật của loa là `smart speaker`, không phải `speaker`.
>
> **Bản 0.3.0-alpha (Phase 2)** thêm entity + điều khiển loa: mỗi loa
> một device với media_player (volume/mute/play/pause/stop/next/
> previous), binary_sensor (online/Wi-Fi/cuộc gọi/yêu thích/bảo hành),
> sensor (âm lượng, trạng thái phát, bài hát, firmware, Wi-Fi, model,
> phòng, ngôn ngữ, kích hoạt, bảo hành), switch tắt microphone, select
> giọng đọc/độ nhạy đánh thức/phản hồi khi gọi, number âm lượng, text
> tên loa/tên khi gọi/địa chỉ, button làm mới/khởi động lại loa. Loa
> mới xuất hiện sẽ tự có entity, không cần reload.
>
> **Bản 0.3.0-alpha đã cài lên HA thật nhưng entry lỗi setup**
> (“Chưa tải”, không device/entity) do `name: null` của media_player
> trong file bản dịch làm bộ nạp bản dịch của HA ném TypeError.
> **0.3.1-alpha là bản vá**: bỏ mọi giá trị null khỏi bản dịch,
> media_player không còn translation key (tên lấy từ device),
> unique_id không đổi, kèm test hồi quy. Entry/backup của người dùng
> không hỏng.
>
> **0.4.0-alpha đổi domain `tung_bach_maika` → `maika_ai`** (tên hiển
> thị Maika AI). Đây là integration mới trong mắt Home Assistant:
> phải **gỡ config entry cũ, cài lại, nhập lại tài khoản MAIKA**;
> entity_id sẽ đổi theo domain mới. Gate 1 PASS ở trên đạt được với
> domain cũ; domain mới chưa cài/kiểm thử trên HA thật.
>
> **Gate 2 volume/mute PASS theo quan sát HA** ngày 2026-12-17
> 23:27–23:29 với 0.4.1-alpha. Giao thức không có lệnh Stop gốc nên
> Stop gửi Pause; trường `mute` của loa là tắt microphone vật lý, còn
> mute âm lượng là volume 0 + khôi phục mức cũ.
>
> **0.5.1-alpha** sửa chẩn đoán cast sau thử loa thật 2026-12-17/18
> (chime/TTS/MP3 public gửi không lỗi nhưng không xác nhận phát):
> envelope CommandHandOver khớp đúng hai implementation tham khảo
> (header ngoài không có dialogRequestId), thêm listener push
> `/connect` + StartListening conversation/media_control, xác chứng
> cast qua GetDeviceInfo live thay vì bản ghi REST chậm, câu nói từ
> loa phát event `maika_ai_voice_command` (nền voice-to-Assist).
> Cast MP3 public + play/pause **PASS theo quan sát HA** ngày
> 2026-12-18 10:04–10:07 (playing ổn định 5/15/25 giây, Pause/Resume
> đúng, khôi phục volume 50).
>
> **0.5.0-alpha (Phase 3 Audio)** thêm cast (URL MP3/AAC/WAV/radio,
> media-source/Media Browser của HA), TTS qua provider HA đã cấu hình
> (Wyoming/Google Translate) bằng `tts.speak` hoặc service
> `maika_ai.speak`, và âm báo xác nhận `maika_ai.chime`. Đặt options
> "Địa chỉ HA cho loa" (vd `http://192.168.1.37:8123`) nếu loa không
> tải được URL nội bộ của HA. Cast/TTS **chưa kiểm chứng phát tiếng
> thật** (Gate 3 phần chime/TTS LAN); sidebar chưa có.
>
> **0.6.0-alpha voice-to-Assist** (IMPLEMENTED, chưa kiểm chứng giọng
> nói thật): câu nói nhận diện bởi loa được mirror qua push stream
> (`speakerConversationResponse`/`rawSpeech`) và — khi bật trong
> options (mặc định **tắt**) — chuyển vào Assist của Home Assistant
> (tiếng Việt, agent/pipeline tùy chọn, từ khóa mở đầu tùy chọn) để
> điều khiển thiết bị đã expose cho Assist (đèn/quạt/máy lạnh/công
> tắc/scene/script...). Rule cục bộ minh bạch cho chính loa xử lý
> trước: "mở nhạc", "tạm dừng nhạc", "bài tiếp theo", "tăng/giảm âm
> lượng", "đặt âm lượng 50 phần trăm", "tắt tiếng"/"bật tiếng".
> Phản hồi chime thành công/thất bại và/hoặc TTS kết quả, chống
> trùng câu và chống vòng lặp echo. Service
> `maika_ai.process_voice_text` test bằng text không cần nói; sensor
> câu lệnh/kết quả gần nhất; event `maika_ai_voice_command` /
> `maika_ai_voice_result`. Giới hạn giao thức: serial nguồn không
> chắc chắn trong frame (nhiều loa thì không tự đoán), và loa vẫn tự
> trả lời song song theo MAIKA — giao thức không cho phép tắt phần
> trả lời đó với tài khoản thường.

Không dùng bản alpha này để thay thế integration đang chạy khi chưa
nghiệm thu Gate 2.

## Nguyên tắc

- LOCAL FIRST, 0 paid API, không phụ thuộc máy chủ cấp key của bên thứ ba.
- Không crack key/license; chỉ dùng tài khoản MAIKA hợp lệ và giao thức
  được phép.
- Không giả lập trạng thái thiết bị, không hardcode dữ liệu loa.
- Không ghi token, mật khẩu, OTP vào log/diagnostics.
- Chức năng không được giao thức hỗ trợ sẽ ghi rõ Unsupported.

## Cài đặt / cập nhật (alpha, kiểm chứng Gate 2)

1. **Backup Home Assistant đầy đủ trước** (Cài đặt → Hệ thống → Backup),
   kể cả khi đã có bản backup gần đây. Nếu đang chạy bản domain cũ
   `tung_bach_maika` (≤0.3.1-alpha): **xóa config entry cũ** trong
   Cài đặt → Thiết bị & dịch vụ trước khi cài bản này, vì domain đã
   đổi thành `maika_ai` và entry cũ không tự chuyển sang được.
2. Cài thủ công: giải nén ZIP phát hành, sao chép thư mục
   `custom_components/maika_ai/` vào `config/custom_components/`
   của Home Assistant, rồi khởi động lại HA.
   Hoặc HACS Custom Repository: mở **HACS → ⋮ → Custom repositories**,
   dán `https://github.com/tungbom56/tung-bach-maika`, chọn loại
   **Integration**, thêm repository, rồi cài/cập nhật **Maika AI**
   và khởi động lại Home Assistant.
3. Vào **Cài đặt → Thiết bị & dịch vụ → Thêm tích hợp → Maika AI**.
4. Nhập **số điện thoại hoặc email + mật khẩu MAIKA** — đúng định danh
   đang thấy loa trong app MAIKA — ngay trong biểu mẫu của Home
   Assistant. **Không gửi mật khẩu qua chat.** Nếu tài khoản chỉ đăng
   nhập bằng Google, hãy đặt mật khẩu MAIKA trong app trước.
5. Kết quả:
   - **PASS Gate 1** (đã đạt 2026-12-17): cấu hình được tạo với tiêu đề
     dạng `MAIKA •••567 (1 loa)` (số loa thật nhận diện được).
   - **Kiểm chứng Gate 2 (0.4.1-alpha, domain maika_ai)**: sau cập nhật + khởi động lại,
     loa xuất hiện thành device với media_player và các entity; thử
     chỉnh volume, play/pause/next/previous và xác nhận loa phản hồi
     thật, trạng thái trong HA khớp. Chưa thử thì chưa báo PASS.
   - Nếu đăng nhập được nhưng 0 loa: **không có cấu hình nào được tạo**;
     biểu mẫu báo lỗi kèm chẩn đoán đã che thông tin nhạy cảm (số bản
     ghi thô/được nhận/bị lọc + lý do, các biến thể truy vấn đã thử).
     Hãy gửi lại nguyên văn phần chẩn đoán đó để phân tích — nó không
     chứa mật khẩu/token/serial đầy đủ.
6. Tùy chọn: chu kỳ quét loa 15–3600 giây (mặc định 60) qua nút
   **Cấu hình** của integration. Diagnostics tải từ trang integration
   đã được che thông tin nhạy cảm.

## Lộ trình theo gate

1. Phase 0 — Audit, chẩn đoán lỗi 0 loa của MAIKA Direct, khung HACS. ✅
2. Phase 1 — Connectivity. **Gate 1: nhận diện ≥1 loa thật. ✅ PASS 2026-12-17**
3. Phase 2 — Core entity + media player (bản này). Gate 2: điều khiển loa thật.
4. Phase 3 — Cast audio, TTS, voice → Assist, âm báo xác nhận. Gate 3.
5. Phase 4 — Sidebar LOA MAIKA (desktop/tablet/mobile, light/dark).
6. Phase 5 — Tích hợp TÙNG BÁCH HOME (lịch gia đình, nhắc việc).
7. Phase 6 — QA, HACS, backup/rollback, Beta.
8. Phase 7 — Theo dõi ổn định 7 ngày trước khi công nhận V1.0 Stable.

## Ghi nhận nghiên cứu và giấy phép

Dự án này là sản phẩm độc lập, không phải bản phái sinh/fork của dự án
nào. Trong quá trình nghiên cứu giao thức và đối chiếu tính năng, nhóm
dự án đã tham khảo tài liệu của hai repository mã nguồn mở sau:

- `trankhanhduy2929-beep/loa-maika-home-assistant` — MIT License,
  Copyright (c) 2026 trankhanhduy2929-beep.
- `nguyentanduyen/maika-direct` — MIT License,
  Copyright (c) 2026 nguyentanduyen.

Mã trong repository này là mã gốc tự viết; xem `LICENSE`. MAIKA là
thương hiệu của chủ sở hữu tương ứng; dự án này không phải sản phẩm
chính thức của MAIKA.
