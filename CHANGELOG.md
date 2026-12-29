# Changelog

## 0.8.0-beta.1 — GĐ01 audit + GĐ02 core stability (PASS OFFLINE, chưa push/chưa cài HA thật)

- GĐ01 audit toàn repo (checkpoint/README/CHANGELOG/manifest/config
  flow/platforms/services/frontend/tests): không thấy secret bị commit
  (token chỉ ở bộ nhớ, mật khẩu chỉ trong config entry, diagnostics
  đã che), API HA đang dùng đều hiện đại (runtime_data,
  async_forward_entry_setups, StaticPathConfig) — tương thích tĩnh
  với Core 2026.11.2 và đích 2026.12.4, chưa chạy hassfest/HACS
  validation thật. Backup trước sửa:
  `dist/backups/pre-gd01-gd02-20261229.tar.gz`.
- Retry HTTP: exponential backoff có trần (1→2→4…→30 giây) thay cho
  tăng tuyến tính; vẫn giới hạn số lần thử như cũ.
- Push stream `/connect`: backoff reconnect chỉ reset khi nhận được
  frame thật (cloud nhận kết nối rồi rớt ngay không còn gây vòng
  reconnect 1 giây); sleep backoff ngắt được ngay khi unload.
- Auth: xử lý 401 chỉ xóa đúng token đã bị từ chối, không xóa token
  mới do task khác vừa login lại (race poll/lệnh đồng thời).
- Coordinator: mọi task nền (verify volume/cast, GetDeviceInfo,
  StartListening, voice) được theo dõi và hủy khi unload entry,
  không còn task gửi lệnh sau khi gỡ integration; verify volume
  debounce thành 1 poll; GetDeviceInfo không xếp trùng theo loa.
- Trạng thái trung thực: loa bị discovery báo offline hoặc biến mất
  khỏi tài khoản thì live playback/pending volume bị dọn, không còn
  hiển thị "playing" giả từ dữ liệu push cũ.
- Giữ nguyên domain `maika_ai`, entity ID, unique ID, config entry
  và service. Test offline 99/99 PASS (thêm test_stability 7 test),
  compile/JSON/JS syntax PASS. **PASS OFFLINE**; giọng nói thật,
  reconnect/restart trên hệ thật vẫn **PENDING PHYSICAL TEST** —
  chờ anh duyệt push + cài beta rồi nghiệm thu, không tự deploy.

## 0.7.1-alpha — Vá nhận câu nói thật (chưa push, chưa cài HA thật)

- Bối cảnh thật 2026-12-18: panel LOA MAIKA 0.7.0-alpha chạy thật
  trên HA (1 loa, 33 entity, chỉnh volume từ panel PASS, log sạch),
  nhưng câu nói thật "bật đèn phòng khách" không tới HA (sensor câu
  lệnh trống) trong khi test text qua Assist bật cả 3 đèn phòng
  khách thành công. Loa tự trả lời "không thể thực hiện" là phản hồi
  gốc MAIKA, không tắt được bằng giao thức tài khoản thường.
- Chấp nhận mọi biến thể frame câu nói: type không phân biệt hoa
  thường, `rawSpeech`/`raw_speech` ở header hoặc payload (trước đây
  chỉ nhận đúng `rawSpeech` ở header nên câu nói có thể bị bỏ im
  lặng).
- Dedupe frame chỉ theo message id thật (`messageId`/`dialogRequestId`
  và biến thể gạch dưới); không còn dùng session id hay chính câu nói
  làm khóa dedupe 120 giây, nên nói lại cùng câu hoặc câu mới trong
  cùng session không bị nuốt.
- Đăng ký StartListening (conversation + media_control) theo từng
  loa/kênh, chỉ đánh dấu xong khi cloud chấp nhận; thất bại thì log
  cảnh báo và thử lại ở lần refresh kế tiếp thay vì mất mirroring cả
  phiên stream. Handshake mới đăng ký lại.
- Log info khi nhận câu nói thật (không ghi nội dung câu), log khi
  bỏ qua vì trùng/echo, sensor kết quả ghi cả trường hợp skipped;
  diagnostics thêm bộ đếm stream/voice/listening đã che nhạy cảm để
  lần test thật sau phân biệt được "frame không tới" với "tới nhưng
  bị bỏ qua".
- Panel: hàng Wi-Fi luôn hiện — SSID thật nếu cloud cấp, nếu không
  ghi rõ đã kết nối/chưa có dữ liệu từ MAIKA thay vì biến mất.
- Test offline thêm test_voice_frame (9 test). Trạng thái:
  IMPLEMENTED offline, **chưa push GitHub, chưa cài/kiểm chứng trên
  HA thật** — chờ anh duyệt push + cập nhật rồi nói lại câu thật.

## 0.7.0-alpha — Sidebar LOA MAIKA (Phase 4, đã cài/kiểm chứng HA thật 2026-12-18)

- Panel sidebar **LOA MAIKA** tự đăng ký khi integration setup, không
  cần tạo dashboard thủ công; frontend vanilla web component, không
  CDN/phụ thuộc ngoài, light/dark theo theme HA, responsive mobile.
- Chỉ hiển thị loa/entity thật của `maika_ai` (nhóm theo device);
  chưa có loa thì hiện trạng thái trống kèm hướng kiểm tra, không dữ
  liệu giả. Điều khiển thật qua service HA: play/pause/next/previous,
  volume/mute, tắt/bật microphone, giọng đọc/độ nhạy/phản hồi khi
  gọi, tên loa/tên khi gọi/địa chỉ, TTS (`maika_ai.speak`), cast URL
  MP3/AAC (`media_player.play_media`), thử câu lệnh text
  (`maika_ai.process_voice_text`), làm mới/khởi động lại loa (có xác
  nhận).
- Test offline 83/83 PASS (thêm test_panel), JS syntax check PASS.
  Trạng thái: IMPLEMENTED offline, **chưa push GitHub, chưa cài/kiểm
  chứng trên HA thật** — chờ anh duyệt rồi mới cập nhật qua HACS.

## 0.6.0-alpha — Voice-to-Assist: ra lệnh cho loa điều khiển thiết bị nhà

- Cast MP3 public + play/pause đã PASS theo quan sát HA 2026-12-18
  (0.5.1-alpha); volume/mute PASS trước đó. Bản này tập trung phần
  còn thiếu: dùng câu nói với loa để điều khiển thiết bị Home
  Assistant, mở nhạc, tăng/giảm âm lượng.
- Giao thức câu nói (đối chiếu research, mã tự viết): câu người dùng
  ở frame `speakerConversationResponse`/`rawSpeech`, phản hồi của
  loa ở namespace SpeechSynthesizer/TextToSpeech nên phân biệt được;
  serial nguồn không chắc chắn; loa vẫn tự trả lời song song, không
  tắt được bằng giao thức tài khoản thường.
- Chuyển câu nói vào Assist chuẩn của HA (`conversation.async_converse`,
  tiếng Việt, conversation_id theo loa, agent/pipeline tùy chọn).
  Chỉ thiết bị đã expose cho Assist mới điều khiển được (allowlist
  của HA). Options: bật/tắt (mặc định tắt), agent id, từ khóa mở
  đầu, phản hồi none/chime/tts/both, volume phản hồi, rule cục bộ.
- Rule cục bộ minh bạch cho chính loa trước Assist: mở/tạm dừng
  nhạc, bài tiếp/trước, tăng/giảm/đặt âm lượng %, tắt/bật tiếng;
  kiểm chứng trạng thái live sau lệnh phát nhạc.
- An toàn: chống trùng câu 8 giây, chống echo phản hồi TTS 30 giây,
  chime thành công chỉ khi Assist/rule thật sự thành công, không tự
  phát ngoài câu lệnh người dùng.
- Sensor câu lệnh gần nhất + kết quả gần nhất (33 entity/loa),
  service `maika_ai.process_voice_text` test bằng text kèm response,
  event `maika_ai_voice_result`.
- Test offline thêm test_voice (17 test). Trạng thái: IMPLEMENTED,
  chưa kiểm chứng giọng nói thật — cần bật options, expose thiết bị
  cho Assist rồi nói câu mẫu với loa.

## 0.5.1-alpha — Chẩn đoán/sửa cast không xác nhận phát + push stream

- **Bằng chứng thật**: chime LAN + TTS Wyoming 2026-12-17 23:39 và
  cast MP3 public dài (SoundHelix) 2026-12-18 09:59 đều gửi không
  lỗi giao diện nhưng media_player vẫn idle, log "cast sent but
  playback not confirmed". Không phải riêng lỗi tải URL LAN.
- Đối chiếu từng khóa JSON với hai repo tham khảo: khác biệt duy nhất
  của envelope là header ngoài CommandHandOver của mình thừa
  `dialogRequestId` (cả hai reference chỉ có messageId/name/
  namespace; dialog id chỉ ở eventHeader AudioPlayer bên trong).
  Đã bỏ cho khớp chính xác. Định danh `toDeviceId=[serial]` đúng
  trường `device_id`, cùng định danh SetVolume đã tới cloud.
- Nguyên nhân khả thi lớn hơn: mình chưa có listener push
  `/connect` và chưa đăng ký StartListening, trong khi reference
  nhận trạng thái live/câu nói qua kênh này và xác chứng cast bằng
  GetDeviceInfo trả về qua push. Bản ghi REST chậm (volume cloud vẫn
  báo 80 sau SetVolume 48) nên xác chứng qua REST không đáng tin.
- Đã thêm: listener `/connect` reconnect backoff, handshake đăng ký
  StartListening conversation + media_control, merge live fields
  (volume/mute/current_playback/latest_playlist) thắng bản ghi REST
  và sống qua poll, mỗi poll xin GetDeviceInfo, xác chứng cast qua
  live state (Resume chỉ khi URL đã nạp mà paused), câu nói từ loa
  phát event `maika_ai_voice_command` (nền voice-to-Assist, chưa
  chuyển Assist). Token không ghi log.
- Test offline 61/61 PASS (thêm test_cast_fix: khóa envelope chính
  xác, frame push, live merge). **Chưa tuyên bố cast đã phát** —
  cần cập nhật HA thật, thử lại MP3 public + nghe xác nhận.

## 0.5.0-alpha — Phase 3 Audio: cast + TTS + âm báo (chưa kiểm chứng loa thật)

- Gate 2 volume/mute **PASS theo quan sát HA** 2026-12-17 23:27–23:29
  với 0.4.1-alpha (volume giữ qua poll, mute/unmute/khôi phục đúng).
  Play/pause chưa kiểm chứng vì loa idle không nội dung.
- Cast: media_player thêm `PLAY_MEDIA` + `BROWSE_MEDIA` — URL
  http(s) trực tiếp (MP3/AAC/WAV/radio), media-source của HA (file
  local, Media Browser, TTS), giao thức quan sát
  `SystemControl/CommandHandOver` + `AudioPlayer/Play` (mediaCard
  format AUDIO_MPEG). URL HA viết lại theo options "Địa chỉ HA cho
  loa". Sau cast xác chứng qua poll, loa nạp URL mà paused thì gửi
  Resume; không giả lập playing.
- TTS: `tts.speak` của HA (Wyoming/Google Translate/provider đã cấu
  hình) phát qua cast; service `maika_ai.speak` nhận text + loa +
  volume thông báo tùy chọn, hàng đợi chống chồng âm theo loa, khôi
  phục volume cũ. Không API trả phí.
- Âm báo: service `maika_ai.chime` (success/failure) với tone WAV tự
  tạo đóng gói trong integration, HA phục vụ static; bật/tắt trong
  options; chỉ phát khi được gọi.
- Options mới: địa chỉ HA cho loa, TTS provider mặc định, bật/tắt
  âm báo. Seek/repeat/shuffle/SoundCloud vẫn UNSUPPORTED.
- Test offline 54/54 PASS. **Chưa phát tiếng thật**: Gate 3 cần cập
  nhật trên HA thật và người dùng nghe xác nhận.

## 0.4.1-alpha — Vá mute/volume sau thử Gate 2 trên HA thật (chưa PASS)

- **Quan sát thật 2026-12-17 23:22** (Maika AI 0.4.0-alpha, loa idle,
  volume 50%): đặt volume 30% → HA hiện 30%; bấm mute/unmute →
  volume tụt 0%; đặt lại 30% → hiện 30% nhưng cờ mute vẫn bật; Play
  khi không có nội dung đang chờ → vẫn idle sau >10 giây; volume
  hiển thị quay về 50% theo poll. Log `maika_ai` không lỗi.
- **Nguyên nhân**: `is_volume_muted` suy từ volume (không lấy trường
  `mute` microphone — phần đó đúng), nhưng volume optimistic bị poll
  REST 60 giây ghi đè bằng bản ghi cloud cũ (50%): bản ghi REST không
  phản ánh SetVolume kịp thời, trạng thái live trong giao thức đến
  qua push stream. Không có refresh xác chứng sau lệnh nên HA không
  phân biệt được lệnh chưa tới loa với bản ghi cloud chậm. Play còn
  tự patch trạng thái playing dù không có nội dung.
- **Bản vá**: store giữ volume vừa lệnh trong cửa sổ xác chứng
  150 giây trước poll cũ, log cảnh báo đã che khi cloud chưa xác
  nhận, hết cửa sổ thì chấp nhận giá trị cloud (không giả lập lâu
  dài); cờ mute âm lượng tường minh tách khỏi microphone; sau lệnh
  volume có poll xác chứng; Play/Pause không nội dung không patch
  trạng thái giả — Resume chỉ phát tiếp nội dung đang chờ, kiểm
  chứng play/pause thật chờ cast/TTS Phase 3.
- Test hồi quy Gate 2 mới (poll cũ không ghi đè, cloud xác nhận,
  hết hạn về giá trị thật, mute/unmute nhất quán, mic mute tách
  riêng). Gate 2 **chưa PASS**: cần cài 0.4.1-alpha và thử lại.

## 0.4.0-alpha — Đổi domain thành maika_ai, tên hiển thị Maika AI

- Theo yêu cầu của chủ dự án ngày 2026-12-17: integration đổi tên từ
  **TÙNG BÁCH MAIKA** (domain `tung_bach_maika`) thành **Maika AI**
  (domain `maika_ai`). Thư mục đổi thành `custom_components/maika_ai/`,
  `DOMAIN = "maika_ai"`, manifest/hacs name “Maika AI”, class nội bộ
  đổi tiền tố `MaikaAi`. Repository GitHub giữ nguyên
  `tungbom56/tung-bach-maika` và URL documentation/issue_tracker cũ.
- **Breaking change**: Home Assistant coi đây là integration mới.
  Người dùng phải gỡ config entry domain cũ, cài lại 0.4.0-alpha,
  nhập lại tài khoản MAIKA; entity_id đổi theo domain mới (unique_id
  theo serial vẫn giữ nguyên hậu tố). Device identifiers theo domain
  mới.
- Gate 1 PASS (2026-12-17, 1 loa online) đạt được với domain cũ;
  domain mới **chưa cài/kiểm thử trên HA thật**, Gate 2 vẫn chưa qua.

## 0.3.1-alpha — Bản vá lỗi setup trên HA thật (Gate 2 chưa kiểm thử)

- **Sự cố 0.3.0-alpha trên HA thật ngày 2026-12-17 23:04**: bản
  0.3.0-alpha đã cài qua HACS nhưng entry báo “Chưa tải”, không có
  device/entity. Log HA thật xác minh nguyên nhân:
  `entity.media_player.media_player.name = null` trong strings.json
  và translations vi/en khiến bộ nạp bản dịch của HA
  (`homeassistant/helpers/translation.py`) gọi
  `string.Formatter().parse(None)` → `TypeError: expected str, got
  NoneType`, integration không setup được. Entry/backup/cấu hình của
  người dùng không hỏng; backup trước cập nhật đã có.
- **Bản vá**: loại bỏ mọi giá trị `null` khỏi strings/translations.
  Media player là entity chính của device (`_attr_name = None`,
  `has_entity_name = True`) nên không còn mục dịch tên và không đặt
  translation key; unique_id giữ nguyên hậu tố `media_player`. Base
  entity hỗ trợ `key=None`.
- Test hồi quy mới quét strings/translations: không giá trị null,
  mọi lá là chuỗi, media_player không translation key. Toàn bộ test
  offline **PASS 41/41**.
- Gate 2 vẫn **chưa kiểm thử**: cần cập nhật 0.3.1-alpha qua HACS,
  khởi động lại HA, xác nhận device/entity xuất hiện rồi thử
  volume/play/pause trên loa thật.

## 0.3.0-alpha — Phase 2 Core Integration (Gate 1 PASS, Gate 2 chưa kiểm thử)

- **Gate 1 PASS ngày 2026-12-17** trên loa thật của chủ dự án: 1 loa,
  online, tên gọi “Loa phòng khách”, model MK100B, firmware 2.64
  (serial không ghi vào tài liệu). Chẩn đoán thật: type của loa là
  `smart speaker` nên hai biến thể truy vấn đầu bị lọc hết, biến thể
  organization-only mới nhận được loa.
- Discovery chấp nhận type `smart speaker` (và biến thể gạch nối/gạch
  dưới) để biến thể đầu tiên thành công. Lọc khóa nhạy cảm mở rộng:
  mọi khóa chứa password/token/secret/otp/auth/credential (kể cả lồng
  nhau, ví dụ `sip_password`) bị loại khỏi attributes/diagnostics/log.
- Lớp lệnh cloud trong `api.py` (giao thức quan sát, mã gốc tự viết):
  SetVolume, PlaybackController Pause/Resume/Next/Previous, Recording
  Mute/Unmute cho microphone, Reboot, GetDeviceInfo; timeout, không
  retry lệnh không idempotent, 401 thì đăng nhập lại đúng một lần.
  Cập nhật settings qua REST PUT với allowlist trường ghi; danh sách
  giọng đọc TTS từ cloud. Không có lệnh Stop gốc: Stop gửi Pause.
  Trường `mute` là tắt microphone, không phải mute âm lượng.
- Entity mỗi loa một device (31 entity/loa): media_player,
  6 binary_sensor, 14 sensor, switch tắt microphone, 3 select
  (giọng đọc/độ nhạy/phản hồi khi gọi), number âm lượng, 3 text
  (tên loa/tên khi gọi/địa chỉ), button làm mới + khởi động lại.
  Loa mới tự có entity qua coordinator callback, không trùng unique_id.
  Trường cloud không cấp thì entity unknown, không dữ liệu giả.
- Translations vi/en cho entity; manifest 0.3.0-alpha.
- Test offline mock mở rộng PASS 37/37. **Chưa điều khiển loa thật**;
  Gate 2 chờ cài cập nhật qua HACS, khởi động lại HA và thử
  volume/play/pause trên loa thật.

## 0.2.0-alpha — Phase 1 Connectivity (Gate 1 sau đó PASS ngày 2026-12-17)

- Repository độc lập của dự án Maika AI (không fork, không remote
  tới repo tham khảo, mã gốc tự viết; repo tham khảo chỉ là tài liệu
  giao thức/tính năng). Repository chính thức của chủ dự án:
  https://github.com/tungbom56/tung-bach-maika (public). Mã đã push
  lên branch `main` của repo chính thức ngày 2026-12-17; Gate 1 chưa
  qua.
- `api.py`: đăng nhập SĐT/email + mật khẩu tới cloud MAIKA, token chỉ giữ
  trong bộ nhớ, tự đăng nhập lại khi 401/hết hạn, timeout + retry kết nối,
  phân loại lỗi rõ (sai credential / không tới được cloud / envelope lạ /
  discovery rỗng kèm chẩn đoán).
- `models.py`: chuẩn hóa bản ghi loa, đếm bản ghi trước/sau lọc kèm lý do
  loại bỏ đã redact, nhận diện envelope thay đổi thay vì trả rỗng im lặng.
- Discovery thử tối đa 4 biến thể truy vấn hợp lệ khi 0 loa
  (type+organization → type-only → organization-only → unfiltered) và ghi
  từng lần thử vào chẩn đoán; phân trang tới khi hết trang đầy.
- `coordinator.py`: poll mặc định 60 giây (tùy chọn 15–3600), refresh rỗng
  không ghi đè loa đã biết (giữ dữ liệu cũ + cờ stale + chẩn đoán), callback
  loa mới cho Phase 2.
- `config_flow.py` thật: xác minh login → token → discovery trước khi tạo
  entry; 0 loa thì không tạo entry im lặng mà báo lỗi chẩn đoán tiếng Việt
  và cho thử lại; chống trùng tài khoản; reauth; options chu kỳ quét.
- `diagnostics.py` redact rộng (mật khẩu/token không xuất hiện, login và
  serial đã che). Chưa có entity loa (chờ Gate 1).
- Test offline mock HTTP: toàn bộ test dự án PASS (xem TEST-REPORT.md của
  workspace dự án). Chưa gọi cloud MAIKA thật, chưa kiểm thử loa thật.

## 0.1.0-alpha — Phase 0 (chưa phát hành, chưa kiểm thử loa thật)

- Audit text-only hai repository tham khảo
  (`loa-maika-home-assistant`, `maika-direct`), cả hai đều MIT.
- Lập giả thuyết chẩn đoán lỗi MAIKA Direct V0.4.0 hiển thị 0 loa
  (chưa kiểm chứng trên Home Assistant thật).
- Dựng khung repository HACS độc lập: `custom_components/maika_ai/`
  với manifest, const, `__init__` tối thiểu, config flow dừng an toàn ở
  trạng thái alpha, strings/translations vi+en, services.yaml trống.
- Chưa có: xác thực tài khoản, phát hiện loa, entity, media player,
  cast/TTS, voice/Assist, sidebar LOA MAIKA.
- Gate tiếp theo: Gate 1 — nhận diện ít nhất một loa thật (Phase 1).
