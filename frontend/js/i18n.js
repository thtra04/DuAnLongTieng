/* Chuyển đổi ngôn ngữ giao diện Tiếng Việt <-> English (VI / EN).
 * - Lưu lựa chọn trong localStorage ("vsub_ui_lang"), hỗ trợ tham số URL ?lang=en hoặc ?lang=vi.
 * - Lưu chuỗi gốc Tiếng Việt bằng WeakMap để đổi qua lại VI <-> EN không mất chữ gốc.
 * - Tự động dịch cả phần tử tạo động (thẻ phim, tập, toast, bảng quản trị…) qua MutationObserver.
 */
(() => {
  const STORAGE_KEY = 'vsub_ui_lang';

  const DICT = {
    // Tiêu đề & Đăng nhập
    'VSub Studio — Tạo phụ đề & dịch video': 'VSub Studio — Video Subtitling, Translation & Dubbing',
    'VS / PHÒNG HẬU KỲ': 'VS / POST-PRODUCTION',
    'VSub / Phòng hậu kỳ': 'VSub / Post-Production',
    'VSub Studio / Phòng sản xuất': 'VSub Studio / Production Room',
    'VSub Studio / Tài khoản': 'VSub Studio / Account',
    '01 / PHIÊN LÀM VIỆC': '01 / WORKSPACE SESSION',
    '01 / Thẻ thành viên': '01 / Member Card',
    '01 / Lời mời': '01 / Invitations',
    '02 / Bảo mật': '02 / Security',
    '03 / Mã mời': '03 / Invite Codes',
    'Mã mời đã tạo': 'Issued invite codes',
    'Quản trị mã mời': 'Invite Code Management',
    'Mã mời': 'Invite Codes',
    'Dọn mã hết hạn': 'Clear expired',
    'Theo dõi, sao chép hoặc thu hồi các mã đăng ký studio, mã nhóm và mã dự án đang chờ.': 'Track, copy, or revoke pending studio registration, team, and project invite codes.',
    'Thu hồi': 'Revoke',
    '+ Tạo mã đăng ký': '+ New invite code',
    'Lưu tạm trên trình duyệt này các mã đăng ký, mã nhóm và mã dự án bạn vừa cấp (tự dọn mã đã hết hạn).': 'Stores registration, team, and project invite codes created on this browser (expired codes are cleaned automatically).',
    'Chưa có mã mời nào còn hạn được tạo trên trình duyệt này.': 'No active invite codes created on this browser yet.',
    '02 / Ê-kíp': '02 / Production Crew',
    'Không gian biên tập lời thoại, phụ đề và giọng nhân vật.': 'Workspace for dialogue editing, subtitles, and character voices.',
    'Tự nghe lời thoại, ra phụ đề khớp giờ': 'Auto speech recognition with time-aligned subtitles',
    'Dịch theo mạch cả phim, giữ đúng tên riêng': 'Context-aware translation preserving character names',
    'Lồng tiếng Việt, mỗi nhân vật một giọng': 'Vietnamese dubbing with distinct voices per character',
    'TÀI KHOẢN STUDIO': 'STUDIO ACCOUNT',
    'Giao diện': 'Appearance',
    'Đăng nhập': 'Sign in',
    'Đăng ký thành viên': 'Create member account',
    'Đăng nhập để mở thư viện của bạn. Dự án của người khác chỉ hiện khi bạn được mời.': 'Sign in to open your library. Other members\' projects appear only when you are invited.',
    'Tên tài khoản': 'Username',
    'Tên đăng nhập': 'Username',
    'Mật khẩu': 'Password',
    'Hiện mật khẩu': 'Show password',
    'Ẩn mật khẩu': 'Hide password',
    'Mã mời dùng một lần': 'One-time invite code',
    'Liên hệ quản trị viên studio để nhận mã mời đăng ký. Mã có hiệu lực 24 giờ.': 'Contact a studio administrator to get a registration invite code. Valid for 24 hours.',
    'Vào studio': 'Enter Studio',
    'Tạo tài khoản': 'Create account',
    'Có mã mời? Đăng ký': 'Have an invite code? Sign up',
    'Đã có tài khoản? Đăng nhập': 'Already have an account? Sign in',
    'Đăng xuất': 'Sign out',
    'Đăng xuất khỏi thiết bị này': 'Sign out from this device',

    // Header & Hero & Stepper
    'Tạo phụ đề · Dịch đa ngôn ngữ · Nung vào video': 'Subtitles · Multilingual Translation · Video Dubbing',
    'Trang cá nhân': 'Profile',
    'Tùy chọn studio': 'Studio options',
    'Đang kiểm tra…': 'Checking…',
    'Nhóm của tôi': 'My Teams',
    'Quản trị': 'Admin',
    'Phụ đề · Dịch · Lồng tiếng': 'Subtitles · Translation · Dubbing',
    'Dịch và lồng tiếng video': 'Translate and dub videos',
    'chỉ trong vài bước': 'in just a few steps',
    'Tải video lên hoặc dán link — VSub tự nghe lời thoại, dịch sang tiếng Việt, rồi cho bạn sửa từng câu và xuất phụ đề hay video lồng tiếng.': 'Upload a video or paste a link — VSub transcribes dialogue, translates into Vietnamese, lets you edit every line, and exports subtitles or dubbed video.',
    'Hơn 40 ngôn ngữ': '40+ languages',
    'Đọc phụ đề có sẵn trên hình': 'On-screen hardsub OCR',
    'Xuất .srt, video nung chữ, video lồng tiếng': 'Export .srt, burned-in & dubbed videos',
    'Các bước thực hiện': 'Workflow steps',
    'Nguồn video': 'Video source',
    'File, link, hoặc phụ đề sẵn': 'File, URL, or existing subtitle',
    'Nguồn': 'Source',
    'Ngôn ngữ & dịch': 'Language & Translation',
    'Chọn nguồn → đích': 'Source → Target',
    'Dịch': 'Translate',
    'Xử lý': 'Processing',
    'Nghe, canh giờ, dịch': 'Transcribe, align, translate',
    'Biên tập & xuất': 'Edit & Export',
    'Sửa lời, chỉnh kiểu, tải về': 'Edit lines, style, export',
    'Biên tập': 'Edit',

    // Bước 1: Thư viện & Nguồn
    'Thư viện / 01': 'Library / 01',
    'Thư viện / Ảnh bìa': 'Library / Cover',
    'Dự án phim': 'Film Projects',
    'Không gian dự án': 'Project Workspace',
    'Tạo bộ phim, thêm từng tập rồi tải video lên hoặc dán liên kết.': 'Create a film project, add episodes, then upload a video or paste a link.',
    'Tạo dự án phim': 'New Film Project',
    'Tạo bộ phim': 'Create Film',
    'Tên bộ phim': 'Film title',
    'Link cả bộ': 'Series URL',
    'Mô tả': 'Description',
    '(không bắt buộc)': '(optional)',
    '— không bắt buộc': '— optional',
    'Dán link nhiều phần thì tool': 'Paste a multi-part URL and the tool will',
    'tạo sẵn từng tập': 'auto-create episodes',
    'kèm tên và thời lượng. Bỏ trống cũng được — tự thêm tập rồi upload video cho mỗi tập.': 'with titles and durations. Or leave blank and add episodes manually.',
    'Làm mới': 'Refresh',
    '← Thư viện': '← Library',
    'Về thư viện': 'Back to Library',
    'Video khác': 'Other video',
    'Quay lại': 'Back',
    'Quay lại studio': 'Back to Studio',
    'Tiếp tục': 'Continue',
    'Hủy': 'Cancel',
    'Huỷ': 'Cancel',
    'Thôi': 'Cancel',
    'Đóng': 'Close',
    'Áp dụng': 'Apply',
    'Áp dụng & nghe thử': 'Apply & preview',
    'Tải lại': 'Reload',
    'Dừng': 'Stop',
    'Kéo thả file từ máy, hoặc dán link YouTube / TikTok / Facebook… để tool tự tải về.': 'Drag & drop a local file, or paste a YouTube / TikTok / Bilibili link to download automatically.',
    'File từ máy': 'Local File',
    'Kéo thả video vào đây': 'Drop video here',
    'hoặc bấm để chọn — mp4, mkv, mov, avi, webm, mp3, wav…': 'or click to browse — mp4, mkv, mov, avi, webm, mp3, wav…',
    'Kiểm tra link': 'Check link',
    'Tool dùng': 'Powered by',
    'để tải, ưu tiên chất lượng tối đa 1080p. Link nhiều phần (bilibili nhiều': 'for downloading (up to 1080p). Multi-part links (Bilibili anthology',
    ', playlist YouTube…) sẽ được hỏi chọn phần. Chỉ tải nội dung bạn có quyền sử dụng.': ', YouTube playlists…) prompt for part selection. Only download content you have rights to use.',
    'Nội dung phụ đề lấy từ đâu?': 'Where should subtitles come from?',
    'Chọn cách tool tạo ra các dòng phụ đề.': 'Choose how subtitle lines are generated.',
    'Tự nghe từ video': 'Auto-transcribe from video',
    'Whisper AI nghe lời thoại và tự viết ra phụ đề, kèm mốc giờ chính xác.': 'Whisper AI transcribes speech into time-aligned subtitles.',
    'Đã có file .srt/.vtt': 'Existing .srt/.vtt file',
    'Nạp phụ đề có sẵn để dịch, chỉnh kiểu chữ và nung vào video.': 'Import existing subtitles to translate, style, or burn into video.',
    'Theo văn bản của tôi': 'Align my script',
    'Bạn dán sẵn lời thoại/kịch bản — tool nghe video rồi canh giờ khớp từng câu.': 'Paste your script — the tool listens to the video and aligns timestamps.',
    'Đọc phụ đề có sẵn trên hình': 'Read on-screen subtitles (OCR)',
    'Video đã in sẵn phụ đề chữ Trung hoặc chữ Anh — đọc chữ đó thay cho nghe, đúng hơn khi nhân vật nói giọng địa phương hoặc nhạc nền lớn.': 'For videos with burned-in Chinese or English subtitles — OCR is more accurate for dialects or loud music.',
    'Chọn file .srt hoặc .vtt': 'Choose .srt or .vtt file',
    'Kéo thả hoặc bấm để chọn': 'Drag & drop or click to browse',
    'Dán văn bản (mỗi câu một dòng, hoặc cả đoạn — tool tự tách theo dấu câu)': 'Paste script (one sentence per line or full paragraphs — auto-split by punctuation)',
    'Nạp từ file .txt': 'Load from .txt',
    'Tải .txt': 'Download .txt',

    // Bước 2: Ngôn ngữ & dịch
    'Chọn ngôn ngữ đang nói trong video, và ngôn ngữ bạn muốn dịch sang.': 'Choose the spoken language in the video and your target translation language.',
    'Ngôn ngữ gốc (trong video)': 'Source language (in video)',
    'Tự động phát hiện': 'Auto-detect',
    'Bật dịch phụ đề': 'Enable subtitle translation',
    'Tắt nếu bạn chỉ muốn phụ đề nguyên ngữ.': 'Turn off if you only want original-language subtitles.',
    'Dịch sang': 'Translate to',
    'Công cụ dịch': 'Translation engine',
    'Chọn engine dịch phù hợp với chất lượng và chi phí bạn cần.': 'Choose the translation engine that best fits your quality and cost needs.',
    'Kiểm tra kết nối': 'Test connection',
    'Phong cách dịch AI': 'AI translation style',
    'Tự nhiên, sát ý': 'Natural & faithful',
    'Tối ưu lồng tiếng, câu ngắn': 'Dubbing-optimized (concise)',
    'Điện ảnh, giàu cảm xúc': 'Cinematic & expressive',
    'Hài hước, bắt trend': 'Playful & trendy',
    'Bối cảnh video': 'Video context',
    '(tuỳ chọn — giúp AI dịch sát nghĩa hơn)': '(optional — helps AI translate more accurately)',
    'Dịch theo mạch cả video': 'Full-video context translation',
    'AI đọc lướt cả kịch bản trước (mạch chuyện, nhân vật, xưng hô, giọng điệu, tên riêng); mỗi đoạn dịch đều kèm lời gốc của cả video; câu nói bị chia nhiều dòng được dịch cả câu rồi chia lại theo trật tự tiếng Việt; dịch xong AI đọc lại toàn bài như biên tập viên để sửa chỗ cứng, lệch xưng hô. Tốn thêm hai lượt gọi API. Nếu đã tách giọng ở bước này, AI còn biết ai (nam / nữ, trẻ / già) đang nói.': 'AI reads the entire script first (plot, characters, pronouns, tone, proper names), translates with full context, merges split sentences before re-splitting naturally, and runs a final editorial review pass.',
    'Bộ thuật ngữ': 'Glossary',
    '(tuỳ chọn — mỗi dòng một quy tắc, dùng cho mọi engine)': '(optional — one rule per line, applies to all engines)',
    'Tra Hán Việt từ kịch bản': 'Extract Sino-Vietnamese terms',
    'Tên riêng, địa danh và thành ngữ Trung → Việt được tra tự động. Quy tắc bạn nhập được ưu tiên.': 'Proper names, places, and idioms (ZH → VI) are looked up automatically. Your rules take priority.',
    'Rút gọn câu vượt khung thời gian': 'Shorten lines exceeding time slot',
    'Rút gọn câu đọc không kịp': 'Shorten lines too long to speak',
    'Dự đoán trước câu nào đọc không kịp rồi viết lại ngắn hơn (tối đa 2 lượt) — với Claude/OpenAI là nhắc AI kèm giới hạn âm tiết, với Google/NLLB là bộ luật rút gọn tiếng Việt (bỏ từ đệm, cụm dài → cụm ngắn). Bật sẵn: recap đọc nhanh thì hơn nửa số câu tiếng Việt vượt tốc độ đọc. Chỉ có tác dụng khi bật dịch.': 'Predicts lines that exceed their speaking window and shortens them (up to 2 passes) using syllable budgets for AI engines or condensation rules for Google/NLLB.',
    'Cấu hình nhận dạng': 'Recognition settings',
    'nâng cao': 'advanced',
    'Thiết bị chạy': 'Compute device',
    'Tự chọn (ưu tiên GPU)': 'Auto (prefer GPU)',
    'Model càng lớn càng chính xác nhưng chậm hơn và tải lâu hơn lần đầu.': 'Larger models are more accurate but slower and take longer to download.',
    'Gợi ý từ khoá cho Whisper': 'Whisper keyword prompt',
    'Nhập tên hoặc thuật ngữ theo ngôn ngữ gốc, cách nhau bằng dấu phẩy. Chỉ dùng khi nghe lời thoại; không đổi tên vai hay viết lại file SRT.': 'Enter names or terms in the source language, separated by commas. Used only during transcription.',
    'Nhận diện người nói': 'Speaker diarization',
    'Tách giọng nam / nữ, nhiều người, tuổi': 'Separate male/female, multiple speakers & age',
    'Phân đoạn đường tiếng để biết': 'Segments the audio track to detect',
    'ai nói lúc nào': 'who speaks when',
    'Nghe cao độ giọng để lúc lồng tiếng': 'Estimates voice pitch so during dubbing',
    'nam đọc giọng nam, nữ đọc giọng nữ, mỗi người một giọng': 'male/female speakers each get distinct matching voices',
    'Nếu đã cài model nhận diện, tách tiếp nhiều người cùng giới bằng véc-tơ giọng và đoán giọng trẻ em; người cao tuổi chọn tay ở bước 4.': 'When diarization models are installed, separates same-gender speakers by voiceprints and estimates child voices.',
    'Số người thực sự có thoại': 'Actual number of speaking roles',
    'Ví dụ: hai khách và một người dẫn đều nói → điền 3. Không tính người chỉ xuất hiện trong hình.': 'Example: 2 guests + 1 host speaking → enter 3. Exclude non-speaking people.',
    'Tách nhạc nền trước khi nghe giọng': 'Separate background music before ASR',
    'Dùng rãnh giọng của Demucs cho cả Whisper và nhận diện người nói, hữu ích khi nhạc lấn thoại. Nếu không tách được, tool dùng tiếng gốc. Rãnh đã tách được dùng lại khi lồng tiếng.': 'Uses Demucs vocal stem for both Whisper and diarization when music overpowers speech. Reused during dubbing.',
    'Tự dùng phụ đề có sẵn trong hình': 'Auto-use burned-in subtitles (OCR)',
    'Video đã in sẵn phụ đề cùng thứ tiếng với lời nói thì tool tự đọc chữ đó và dùng thay chữ nghe được — đúng tên riêng, chữ đồng âm hơn; chỗ không có phụ đề vẫn dùng lời nghe được. Lần đầu tải mô hình đọc chữ ~11 MB. Chỉ áp dụng khi “Tự nghe từ video”.': 'When burned-in subtitles match the spoken language, OCR replaces ASR text for better proper-name accuracy (~11 MB model on first run).',
    'Tự sửa khi phụ đề bị hụt': 'Auto-fill missing speech gaps',
    'Tìm tiếng nói trong khoảng chưa có chữ, nghe bù và đánh dấu đoạn còn nghi thiếu lời để kiểm tra ở bước 4.': 'Detects speech in unsubtitled gaps, transcribes them, and flags uncertain segments for review in Step 4.',
    'Lọc khoảng lặng (VAD)': 'Voice Activity Detection (VAD)',
    'Nhanh hơn với video phỏng vấn/thuyết trình, nhưng hay': 'Faster for interviews/talks, but may',
    'cắt mất đoạn hát': 'clip singing segments',
    'trong video ca nhạc. Nên để tắt nếu không chắc.': 'in music videos. Leave off if unsure.',
    'Bắt đầu xử lý': 'Start Processing',
    'Chỉ dịch lại': 'Re-translate only',
    'Chỉ dịch lại phụ đề': 'Re-translate subtitles only',
    'Dự án này đã có lời thoại.': 'This project already has transcribed dialogue.',
    'giữ nguyên lời gốc, mốc giờ và vai — đổi engine, bối cảnh hay bộ thuật ngữ ở trên rồi bấm. Dự án chưa có vai (làm từ bản cũ) thì lượt này tự tách giọng nam / nữ nếu ô đó đang bật.': 'keeps original text, timestamps, and speakers — change engine, context, or glossary above and click.',
    'là chạy lại từ đầu, kể cả nghe lại video.': 're-runs everything from scratch, including transcription.',
    'Cache AI đang kiểm tra…': 'Checking AI cache…',
    'Xoá cache AI': 'Clear AI cache',
    'Bộ nhớ dịch đang kiểm tra…': 'Checking translation memory…',
    'Thiết lập Hugging Face và kiểm tra kết quả': 'Hugging Face setup & check',
    'Kiểm tra quyền tải': 'Check access',
    'Tạo token đọc': 'Create read token',
    'Dùng cách không cần token': 'Use tokenless mode',
    '(chọn trong gợi ý, hoặc gõ tên model của endpoint bạn dùng)': '(pick from suggestions or type your endpoint model name)',

    // Bước 3: Xử lý
    'Chờ khởi động…': 'Waiting to start…',
    'đang chuẩn bị…': 'preparing…',
    'Tới bước biên tập': 'Go to Editor',
    'Sửa cấu hình và chạy lại': 'Edit settings & retry',

    // Bước 4: Biên tập & xuất
    'Màn ảnh': 'Preview',
    'Bản xem trước': 'Preview',
    'Video gốc': 'Original video',
    'Bản lồng tiếng': 'Dubbed version',
    'Lời gốc': 'Original',
    'Bản dịch': 'Translation',
    'Nguyên ngữ': 'Original only',
    'Song ngữ': 'Bilingual',
    'Kịch bản theo phút': 'Script by minute',
    'Chọn phút để nghe và so lời gốc với bản dịch. Câu vắt qua hai phút vẫn là một câu.': 'Pick a minute range to listen and compare original vs. translation.',
    'Dịch câu thiếu': 'Translate missing',
    'Dịch gọn câu dài': 'Shorten long lines',
    'Hoàn tác dịch gọn': 'Undo shorten',
    'Dịch lại…': 'Re-translate…',
    'Phân giọng': 'Identify speakers',
    'Lưu kịch bản': 'Save script',
    '+ Thêm câu': '+ Add line',
    'Thêm câu': 'Add line',
    'Dòng trước': 'Prev line',
    'Dòng sau': 'Next line',
    'Dòng thời gian': 'Timeline',
    'Thu phóng': 'Zoom',
    'Xem trọn': 'Fit all',
    'Kéo khối để dời mốc giờ · kéo mép để co giãn · kéo sang rãnh khác để đổi vai': 'Drag blocks to move timestamps · drag edges to resize · drag across tracks to change speaker',
    'Duyệt kịch bản sau dịch': 'Review dubbing script',
    'Dựng kịch bản': 'Build script',
    'Duyệt kịch bản này': 'Approve script',
    'Xem & nghe câu đang chọn': 'Preview selected line',
    'Chỉ đề xuất lời đọc ngắn hơn khi dựng kịch bản; không đổi chữ trong phụ đề.': 'Only suggests shorter spoken phrasing when building script; keeps subtitles unchanged.',
    'Bật lồng tiếng': 'Enable dubbing',
    'Lồng tiếng': 'Dubbing',
    'Duyệt kịch bản ở trên để bật. Video sẽ đọc đúng lời đã duyệt.': 'Approve the script above to enable. Dubbing will read the approved lines.',
    'Đọc bản dịch thành tiếng Việt và ghép vào video, canh khớp mốc giờ phụ đề.': 'Synthesizes Vietnamese speech and mixes it into the video synced to subtitle timestamps.',
    'đọc bản dịch thành tiếng Việt': 'synthesize Vietnamese dubbing',
    'Giọng đọc': 'Voice',
    'Chọn giọng để nghe thử và lồng tiếng': 'Choose a voice for preview & dubbing',
    'Đang tải danh sách giọng…': 'Loading voices…',
    'Phong cách đọc': 'Speaking style',
    'Giọng cho từng nhân vật': 'Per-character voices',
    'Ô "Giọng đọc" ở trên áp dụng cho những dòng chưa nhận ra ai nói.': 'The default Voice above applies to lines without an assigned speaker.',
    'Tiếng gốc của video': 'Original video audio',
    'Bỏ giọng gốc, giữ nhạc nền và tiếng động (khuyên dùng)': 'Remove original vocals, keep music & SFX (recommended)',
    'Giữ nguyên tiếng gốc, hạ nhỏ khi có người đọc': 'Keep original audio, duck during speech',
    'Thay hẳn tiếng gốc — chỉ còn giọng đọc': 'Replace original audio completely',
    'Tách giọng khỏi nhạc bằng Demucs, chạy trên CPU khoảng bằng thời lượng video. Không cài được thì tự lùi về cách giữ tiếng gốc.': 'Separates vocals via Demucs (~1× realtime on CPU); falls back to ducking if unavailable.',
    'Tự cân âm lượng': 'Auto-level volume',
    'Chuẩn hoá giọng đọc lên sát mức tối đa, và hạ nền thêm nếu tiếng gốc còn to quá. Giọng TTS ra nhỏ hơn thoại gốc trong phim nên để nguyên sẽ lép.': 'Normalizes TTS loudness and lowers background audio so dubbed speech stays clear.',
    'Âm lượng giọng đọc': 'Dubbing volume',
    'Âm lượng tiếng gốc': 'Original audio volume',
    'Tiếng gốc chỉ nhỏ lại khi có người đọc': 'Duck original audio only during speech',
    'Đoạn không ai đọc vẫn nghe nguyên nhạc và tiếng động. Bỏ chọn để giảm đều suốt cả video.': 'Keeps full music & SFX during silent gaps. Uncheck for constant attenuation.',
    'Tăng tốc tối đa': 'Max speedup',
    '(khi lời đọc dài hơn khung)': '(when speech exceeds slot)',
    '(mức tối đa)': '(maximum)',
    'Kiểu phụ đề': 'Subtitle style',
    'Cỡ chữ': 'Font size',
    'Vị trí': 'Position',
    'Dưới': 'Bottom',
    'Giữa': 'Middle',
    'Trên': 'Top',
    'Lề dọc': 'Vertical margin',
    'Màu chữ': 'Text color',
    'Màu viền': 'Outline color',
    'Độ dày viền': 'Outline width',
    'Chữ đậm': 'Bold',
    'Nền hộp mờ': 'Semi-transparent box',
    'thay cho viền chữ': 'instead of outline',
    'Ký tự / dòng hiển thị': 'Chars per line',
    'Độ dài tối đa 1 dòng phụ đề': 'Max characters per line',
    'Lệch giờ (giây)': 'Time offset (sec)',
    'Che phụ đề có sẵn trong video': 'Mask burned-in subtitles',
    'Video gốc đã có chữ nung sẵn thì che đi, rồi đặt phụ đề mới đúng chỗ đó.': 'Covers original burned-in captions and places new subtitles over the masked region.',
    'Dò lại': 'Re-detect',
    'Che khi xuất': 'Mask on export',
    'Cách che': 'Mask mode',
    'Làm mờ': 'Blur',
    'Hộp tối': 'Dark box',
    'Mép trên (% khung)': 'Top edge (% frame)',
    'Chiều cao dải (%)': 'Band height (%)',
    'Bề ngang (%)': 'Width (%)',
    'Đặt phụ đề mới vào dải': 'Place new subtitles in band',
    '. Khung mờ trên video là bản xem trước.': '. The blurred box on the video is a preview.',
    'Xuất kết quả': 'Export',
    'Xuất file': 'Export Files',
    'File đã tạo': 'Generated files',
    '.SRT song ngữ': 'Bilingual .SRT',
    'phổ biến nhất, mở được mọi nơi': 'most compatible format',
    'gốc + dịch trên 2 dòng': 'original + translation on 2 lines',
    'dùng cho web / HTML5': 'for web / HTML5 players',
    'toàn bộ lời thoại, không mốc giờ': 'plain transcript without timestamps',
    'Video nung phụ đề': 'Hardsubbed video',
    'chữ dính vào hình, encode lại — lâu nhất': 'burned into video, re-encoded',
    'Video phụ đề bật/tắt': 'Softsubbed video',
    'gắn dạng track, rất nhanh': 'muxed subtitle track, fast',
    'Video lồng tiếng': 'Dubbed video',
    'File tiếng .WAV': 'Dubbed audio .WAV',
    'chỉ track lồng tiếng, để tự dựng': 'dubbing track only for external editing',
    'Khoảng thời gian': 'Time range',
    'Bắt đầu (phút:giây)': 'Start (mm:ss)',
    'Kết thúc (phút:giây)': 'End (mm:ss)',
    'Tốc độ encode': 'Encode preset',
    'Rất nhanh (chất lượng thấp hơn)': 'Very fast (lower quality)',
    'Cân bằng': 'Balanced',
    'Chậm (nén tốt hơn)': 'Slow (better compression)',
    'Chất lượng (CRF — nhỏ hơn = nét hơn, file nặng hơn)': 'Quality (CRF — lower = sharper, larger file)',

    // Cài đặt giao diện
    'Cài đặt': 'Settings',
    'Cài đặt giao diện': 'Appearance Settings',
    'Đóng cài đặt giao diện': 'Close appearance settings',
    'Khung xem thử / 01': 'Preview / 01',
    'Bảng màu': 'Color palette',
    'Màu nhấn': 'Accent color',
    'Màu gốc': 'Default',
    'Chiều sâu 3D': '3D depth',
    'Khung phim xếp lớp với mọi bảng màu. Tắt để dùng khung phẳng.': 'Layered film-frame elevation across palettes. Turn off for flat surfaces.',
    'Giảm chuyển động': 'Reduce motion',
    'Tắt hiệu ứng động. Khi không bật, dùng cài đặt của thiết bị.': 'Disables UI animations. Follows system preference when off.',
    'Áp dụng ngay trên thiết bị này. Không thay đổi video xuất.': 'Applied immediately on this device. Does not affect exported videos.',
    'Về mặc định': 'Reset defaults',
    'Ngôn ngữ giao diện': 'Interface language',

    // Trang cá nhân, Nhóm, Quản trị
    'Cá nhân': 'Personal',
    'Hồ sơ': 'Profile',
    'Chỉnh sửa hồ sơ': 'Edit profile',
    'Lưu hồ sơ': 'Save profile',
    'Tên hiển thị': 'Display name',
    'Để trống để dùng tên đăng nhập.': 'Leave blank to use your username.',
    'Email liên hệ': 'Contact email',
    'Không dùng để đăng nhập hay khôi phục mật khẩu.': 'Not used for login or password recovery.',
    'Công việc trong ê-kíp': 'Crew role',
    'Mô tả công việc của bạn, không thay đổi quyền tài khoản.': 'Describes your role; does not change account permissions.',
    'Giới thiệu': 'Bio',
    'Giới thiệu (tối đa 500 ký tự)': 'Bio (up to 500 characters)',
    'Ngày tham gia': 'Joined',
    'Quyền tài khoản': 'Account role',
    'Đổi mật khẩu': 'Change password',
    'Mật khẩu hiện tại': 'Current password',
    'Mật khẩu mới (10–128 ký tự)': 'New password (10–128 chars)',
    'Nhập lại mật khẩu mới': 'Confirm new password',
    'Sau khi đổi, bạn vẫn đăng nhập trên thiết bị này. Các thiết bị khác sẽ cần đăng nhập lại.': 'You stay signed in on this device. Other devices will need to sign in again.',
    'Nhóm & cộng tác': 'Teams & Collaboration',
    'Nhóm & mã mời': 'Teams & Invite Codes',
    'Nhóm sản xuất': 'Production Teams',
    'Các nhóm': 'Teams',
    'Tạo nhóm': 'Create team',
    'Tạo nhóm làm phim': 'Create production team',
    'Tên nhóm mới': 'New team name',
    'Tham gia bằng mã': 'Join with code',
    'Dùng mã mời': 'Apply code',
    'Mã nhóm hoặc mã dự án': 'Team or project code',
    'Cùng một ê-kíp, đúng từng bộ phim. Mã nhóm và mã dự án được cấp riêng.': 'Collaborate by film project. Team and project invite codes are issued separately.',
    'Dự án nhóm cần hai bước: vào nhóm bằng mã TM, rồi dùng mã PJ của dự án.': 'Team projects take two steps: join the team (TM code), then join the film (PJ code).',
    'Bạn là trưởng nhóm. Mời từng người vào nhóm trước khi chia sẻ phim.': 'You are the team owner. Invite members to the team before sharing films.',
    'Thành viên nhóm vẫn cần mã riêng của dự án để cộng tác.': 'Team members still need a project-specific invite code to collaborate.',
    'Cộng tác': 'Collaborate',
    'Quản trị studio': 'Studio Admin',
    'Phòng điều hành': 'Control Room',
    'Quản trị viên': 'Administrator',
    'Thành viên': 'Member',
    'Danh bạ tài khoản': 'Member directory',
    'Danh bạ / Nhóm': 'Directory / Teams',
    'Phân công / Dự án': 'Assignments / Projects',
    'Phân công dự án': 'Project assignments',
    'Tạo mã đăng ký': 'Create invite code',
    'Mọi trạng thái': 'All statuses',
    'Đang hoạt động': 'Active',
    'Đã khóa': 'Locked',
    'Đổi quyền hoặc khóa tài khoản khác. Khóa tài khoản sẽ kết thúc các phiên đăng nhập của người đó.': 'Change roles or lock accounts. Locking an account ends all active sessions.',
    'Quản lý người được vào studio, các ê-kíp và quyền cộng tác trên từng bộ phim.': 'Manage studio members, production teams, and per-film permissions.',
    'Quản lý cộng tác viên của từng bộ phim. Dự án cũ chưa có chủ có thể giao cho trưởng nhóm.': 'Manage collaborators for each film. Unowned legacy projects can be assigned to a team owner.',
    'Quản lý người cộng tác theo từng bộ phim. Để chia sẻ video lẻ, gán video vào một tập trong thư viện.': 'Manage collaborators per film. Assign standalone videos to an episode to share them.',
    'Mở danh sách thành viên để mời hoặc gỡ người khỏi nhóm. Chỉ có thể giải tán nhóm không còn dự án.': 'Open member list to add or remove people. Only teams with no films can be disbanded.',
    'Tải ảnh lên': 'Upload image',
    'Dùng bìa tự động': 'Use auto cover',
    'Chọn ảnh JPG, PNG hoặc WebP, tối đa 5 MB. Ảnh bìa không thay đổi nội dung video.': 'Choose JPG, PNG, or WebP (max 5 MB). Cover image does not modify the video.',

    // Giới thiệu đồ án / footer
    'Sinh viên thực hiện': 'Student',
    'Mã số sinh viên': 'Student ID',
    'Lớp': 'Class',
    'Giảng viên hướng dẫn': 'Advisor',
    'Đơn vị': 'Institution',
    'Đồ án tốt nghiệp · Ngành Công nghệ phần mềm': 'Graduation Thesis · Software Engineering',
    'Khoa Công nghệ thông tin · Trường Đại học Tài nguyên và Môi trường TP.HCM': 'Faculty of Information Technology · Ho Chi Minh City University of Natural Resources and Environment',
    'Ứng dụng lồng tiếng video tự động đa nhân vật với dịch máy đa ngữ ràng buộc đẳng thời': 'Automatic Multi-Speaker Video Dubbing with Isochronous Multilingual Machine Translation',

    // Các nhãn động từ JS (films.js, boot.js, editor.js, dubbing.js, crew.js, export.js)
    'BỘ PHIM': 'FILM PROJECT',
    'Bộ phim': 'Film project',
    'Thêm ảnh': 'Add cover',
    '+ Thêm tập': '+ Add episode',
    'Thêm tập': 'Add episode',
    'Đổi tên': 'Rename',
    'Xoá bộ': 'Delete film',
    'Đưa video vào': 'Import video',
    'Mở biên tập': 'Open editor',
    'Mở ra sửa': 'Open editor',
    'Xem bản lồng tiếng': 'Watch dubbed',
    'Xem video đã xuất': 'Watch exported',
    'Chưa đặt tên tập': 'Untitled episode',
    'Chưa có video — cần dán link hoặc upload': 'No video yet — paste a link or upload',
    'Phụ đề của tập này đã bị xoá': 'Subtitles for this episode were removed',
    'Chưa xuất file nào': 'No exported files yet',
    'Đã xuất:': 'Exported:',
    'Ghim': 'Pin',
    'Bỏ ghim': 'Unpin',
    'Đã ghim': 'Pinned',
    'Tìm dự án phim': 'Search film projects',
    'Tìm dự án phim theo tên, mô tả, tập…': 'Search film projects by name, description, or episode…',
    'Chỉ hiện dự án đã ghim': 'Show pinned projects only',
    'Ghim dự án lên đầu': 'Pin project to top',
    'Bỏ ghim dự án': 'Unpin project',
    'Không có dự án phù hợp.': 'No matching projects.',
    'Chủ dự án': 'Owner',
    'Biên tập viên': 'Editor',
    'Chỉ xem': 'Viewer',
    'có link cả bộ': 'series link attached',
    'Xử lý video sẵn sàng': 'Video engine ready',
    'Nung phụ đề được': 'Burn-in ready',
    'Có GPU tăng tốc': 'GPU accelerated',
    'Chạy bằng CPU': 'Running on CPU',
    'GPU sẵn sàng': 'GPU ready',
    'Whisper sẵn sàng': 'Whisper ready',
    'Lồng tiếng sẵn sàng': 'Dubbing ready',
    'Theo video': 'Follow video',
    'Đã xử lý xong': 'Processing complete',
    'Có dấu hiệu tiếng nói nhưng chưa có chữ. Bấm mốc để nghe kiểm tra và bổ sung:': 'Speech detected without text. Click a timestamp to review and add:',
    'Bộ nhớ dịch: chưa có câu nào. Mỗi lần bạn sửa bản dịch ở bước 4 rồi xuất, tool ghi nhớ để lần sau dịch theo.': 'Translation memory: empty. Edits exported in Step 4 are remembered for future translations.',
    'Đã làm': 'Completed',
    'trong': 'of',
    'tập': 'episodes',
    'Champagne sáng': 'Light Champagne',
    'Chưa gán vai': 'Unassigned',
    '+ Tạo vai mới': '+ New role',
    'Giữ vai này làm mẫu': 'Pin as reference',
    'Bỏ đánh dấu câu mẫu': 'Unpin reference',
    'Vai trong phim': 'Active roles',
    'Nhân vật Nam': 'Male characters',
    'Nhân vật Nữ': 'Female characters',
    'Chưa có dữ liệu': 'No data',
    'Chưa bổ sung': 'Not provided',
    'Ngôn ngữ': 'Language',
    'Tài khoản': 'Account',
    'Sửa tiếp': 'Continue editing',
    'Bấm': 'Click',
    'Dò phụ đề nung sẵn': 'Detect hardsubs',
    'Tải xuống': 'Download',
    'Tải': 'Download',
    'Sao chép': 'Copy',
    'Đã chép': 'Copied',
    'Lưu': 'Save',
    'Xoá': 'Delete',
    'Tất cả': 'All',

    // Placeholders & Titles
    'Bạn phụ trách phần nào của bộ phim?': 'What is your role on this project?',
    'Nội dung, thể loại, nguồn, ghi chú cho người cùng làm…': 'Synopsis, genre, source, notes for collaborators…',
    'Tìm theo tên, tên đăng nhập hoặc nhóm': 'Search by name, username, or team',
    'VD: Nguyễn Văn A, VieNeu-TTS, FastAPI': 'e.g. John Doe, VieNeu-TTS, FastAPI',
    'VD: video hướng dẫn nấu ăn, giọng vui vẻ, nhiều tiếng lóng': 'e.g. cooking tutorial, upbeat tone, casual slang',
    'Ví dụ: Biên dịch phụ đề': 'e.g. Subtitle Translator',
    'Ví dụ: Tổ biên tập A': 'e.g. Editing Team A',
    'Ví dụ: Đại Hán Thiên Mệnh Nhân': 'e.g. Demo Film Series',
    'Để trống để tự ước lượng': 'Leave blank to auto-estimate',
    'Chọn file phụ đề .srt hoặc .vtt': 'Choose .srt or .vtt subtitle file',
    'Chọn file video từ máy': 'Choose video file from device',
    'Danh mục quản trị': 'Admin navigation',
    'Không gian làm việc': 'Workspace',
    'Nguồn đang xem': 'Active source',
    'Số liệu studio': 'Studio metrics',
    'Thu phóng dòng thời gian': 'Timeline zoom',
    'Trạng thái': 'Status',
    'Tìm thành viên': 'Search members',
    'Điều hướng tài khoản': 'Account navigation',
    'Chạy hoàn toàn trên máy bạn — video không rời khỏi máy (trừ khi dùng engine dịch online).': 'Runs locally on your machine — videos stay private (except when using online translation engines).',
    'Gọi thử một câu ngắn với key, endpoint và model đang nhập': 'Test a short prompt with the entered key, endpoint, and model',
    'Chỉ dịch các dòng có lời gốc nhưng chưa có bản dịch trong phút đã chọn, bằng engine ở bước 2': 'Translate only untranslated lines in the selected minute using the Step 2 engine',
    'Dịch lại cho gọn những dòng đang gắn nhãn Dài hoặc cps vàng, bằng engine đang chọn ở bước 2': 'Condense lines marked Long or high-CPS using the Step 2 engine',
    'Giữ nguyên lời thoại đã nhận dạng, mốc giờ và vai; chỉ viết lại bản dịch': 'Keep original speech, timestamps, and speakers; rewrite translation only',
    'Nhận diện và lưu vai từ tiếng gốc. Giữ nguyên lời thoại, bản dịch và mốc giờ.': 'Identify and save speakers from original audio. Keeps text and timestamps.',
    'Về bước 2 để đổi engine, bối cảnh, thuật ngữ rồi dịch lại — không phải tải video lên lại': 'Return to Step 2 to change engine, context, or glossary and re-translate without re-uploading',
  };

  // Các mẫu câu động có biến số (Tập 01, Đã làm 1 trong 2 tập, 33 dòng thoại...)
  const PATTERNS = [
    [/^Tập\s+(\d+)\s*—\s*bản lồng tiếng$/i, 'Episode $1 — Dubbed'],
    [/^Tập\s+(\d+)\s*—\s*video đã xuất$/i, 'Episode $1 — Exported'],
    [/^Tập\s+(\d+)$/i, 'Ep $1'],
    [/^Đã làm\s+(\d+)\s+trong\s+(\d+)\s+tập$/i, 'Completed $1 of $2 episodes'],
    [/^CHƯA CÓ VIDEO\s*—\s*(\d+)\s+TẬP$/i, 'NO VIDEO YET — $1 EPISODES'],
    [/^ĐÃ LÀM\s*—\s*(\d+)\s+TẬP$/i, 'COMPLETED — $1 EPISODES'],
    [/^Tạo\s+(.+)$/i, 'Created $1'],
    [/^(\d+)\s+dòng(?:\s+thoại)?$/i, '$1 lines'],
    [/^(\d+)\s+vai$/i, '$1 roles'],
    [/^(\d+)\s+tập$/i, '$1 episodes'],
    [/^(\d+)\s+thành viên$/i, '$1 members'],
    [/^(\d+)\s+bộ phim$/i, '$1 films'],
    [/^(\d+)\s+nhóm$/i, '$1 teams'],
    [/^(\d+)\s+phút$/i, '$1 min'],
    [/^(\d+)\s+dòng\s*·\s*sửa và xuất$/i, '$1 lines · edit & export'],
    [/^Rút gọn\s+(\d+)\s+câu dài$/i, 'Shorten $1 long lines'],
    [/^Nam\s+(\d+)(\s*·\s*mẫu)?$/i, 'Male $1$2'],
    [/^Nữ\s+(\d+)(\s*·\s*mẫu)?$/i, 'Female $1$2'],
    [/^Đã ghim\s*\((\d+)\)$/i, 'Pinned ($1)'],
    [/^(\d+)\s+giây$/i, '$1 sec'],
    [/^Google Translate \(miễn phí\)$/i, 'Google Translate (free)'],
    [/^NLLB-200 \(offline, chạy trên máy\)$/i, 'NLLB-200 (offline, local)'],
  ];

  // Bỏ qua các vùng nội dung do người dùng tạo (phụ đề, mô tả phim, nhật ký)
  const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'CODE', 'PRE', 'TEXTAREA', 'SVG']);
  const SKIP_SELECTOR = '.ep-desc, .film-desc, .cue-orig, .cue-tr, .cue-text, .log-box, [data-no-i18n]';

  const origText = new WeakMap();
  const origAttr = new WeakMap();
  const ATTRS = ['placeholder', 'title', 'aria-label', 'label'];

  let currentLang = detectInitialLang();
  let applying = false;
  let observer = null;

  function detectInitialLang() {
    try {
      const q = new URLSearchParams(location.search).get('lang');
      if (q === 'en' || q === 'vi') {
        localStorage.setItem(STORAGE_KEY, q);
        return q;
      }
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved === 'en' || saved === 'vi') return saved;
    } catch (_) {}
    return 'vi';
  }

  function translateText(raw) {
    if (!raw) return raw;
    const lead = raw.match(/^\s*/)[0];
    const trail = raw.match(/\s*$/)[0];
    const core = raw.trim().replace(/\s+/g, ' ');
    if (!core) return raw;
    if (DICT[core]) return lead + DICT[core] + trail;
    for (const [re, rep] of PATTERNS) {
      if (re.test(core)) return lead + core.replace(re, rep) + trail;
    }
    return raw;
  }

  function shouldSkip(el) {
    if (!el || el.nodeType !== 1) return false;
    if (SKIP_TAGS.has(el.tagName)) return true;
    if (el.closest && el.closest(SKIP_SELECTOR)) return true;
    return false;
  }

  function applyNode(node) {
    if (!node) return;
    if (node.nodeType === 3) {
      const p = node.parentElement;
      if (!p || shouldSkip(p)) return;
      if (!origText.has(node)) {
        const v = node.nodeValue || '';
        if (!v.trim()) return;
        origText.set(node, v);
      }
      const base = origText.get(node);
      const next = currentLang === 'en' ? translateText(base) : base;
      if (node.nodeValue !== next) node.nodeValue = next;
      return;
    }
    if (node.nodeType !== 1 || shouldSkip(node)) return;

    let saved = origAttr.get(node);
    for (const attr of ATTRS) {
      if (!node.hasAttribute(attr)) continue;
      if (!saved) {
        saved = {};
        origAttr.set(node, saved);
      }
      if (!(attr in saved)) saved[attr] = node.getAttribute(attr);
      const base = saved[attr];
      const next = currentLang === 'en' ? translateText(base) : base;
      if (node.getAttribute(attr) !== next) node.setAttribute(attr, next);
    }

    for (const child of node.childNodes) applyNode(child);
  }

  function updateControls() {
    document.documentElement.lang = currentLang;
    document.title = currentLang === 'en'
      ? 'VSub Studio — Video Subtitling, Translation & Dubbing'
      : 'VSub Studio — Tạo phụ đề & dịch video';
    document.querySelectorAll('[data-lang-toggle]').forEach(btn => {
      const isEn = currentLang === 'en';
      btn.textContent = isEn ? 'EN / VI' : 'VI / EN';
      btn.setAttribute('aria-pressed', String(isEn));
      btn.title = isEn ? 'Switch to Vietnamese (Tiếng Việt)' : 'Switch to English (Tiếng Anh)';
    });
    const sel = document.getElementById('lookLang');
    if (sel && sel.value !== currentLang) sel.value = currentLang;
  }

  function applyAll(root) {
    applying = true;
    try {
      applyNode(root || document.body);
      updateControls();
    } finally {
      if (observer) observer.takeRecords();
      applying = false;
    }
  }

  function setLang(lang) {
    const next = lang === 'en' ? 'en' : 'vi';
    currentLang = next;
    try { localStorage.setItem(STORAGE_KEY, next); } catch (_) {}
    applyAll(document.body);
  }

  function toggleLang() {
    setLang(currentLang === 'en' ? 'vi' : 'en');
  }

  function init() {
    document.querySelectorAll('[data-lang-toggle]').forEach(btn => {
      btn.addEventListener('click', toggleLang);
    });
    const sel = document.getElementById('lookLang');
    if (sel) {
      sel.value = currentLang;
      sel.addEventListener('change', () => setLang(sel.value));
    }

    applyAll(document.body);

    observer = new MutationObserver(mutations => {
      if (applying) return;
      applying = true;
      try {
        for (const m of mutations) {
          if (m.type === 'childList') {
            if (currentLang === 'en') m.addedNodes.forEach(n => applyNode(n));
          } else if (m.type === 'characterData' && m.target) {
            const val = m.target.nodeValue || '';
            if (!val.trim()) continue;
            if (currentLang === 'vi') {
              origText.set(m.target, val);
            } else {
              const prevBase = origText.get(m.target);
              if (prevBase === undefined || val !== translateText(prevBase)) {
                origText.set(m.target, val);
                applyNode(m.target);
              }
            }
          }
        }
      } finally {
        observer.takeRecords();
        applying = false;
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  }

  window.VSubI18n = {
    get lang() { return currentLang; },
    setLang,
    toggleLang,
    t: (s) => (currentLang === 'en' ? translateText(s) : s),
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
