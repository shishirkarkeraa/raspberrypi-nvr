document.addEventListener('DOMContentLoaded', () => {
    let recordings = [];
    let motionEvents = [];
    let currentIndex = 0;
    let isLiveMode = true;
    let isScrubbingTimeline = false;
    let pendingStartOffset = 0;
    let pendingAutoplay = false;
    let currentClipStartOffset = 0;
    let videoStartTime = null;
    let motionConfig = null;
    let draftZone = null;
    let isDrawingZone = false;
    let zoneStart = null;

    try {
        const dataEl = document.getElementById('recordings-data');
        recordings = dataEl && dataEl.textContent.trim() ? JSON.parse(dataEl.textContent) : [];
    } catch (error) {
        console.error('Failed to parse recordings JSON data:', error);
    }
    try {
        const motionDataEl = document.getElementById('motion-events-data');
        motionEvents = motionDataEl && motionDataEl.textContent.trim() ? JSON.parse(motionDataEl.textContent) : [];
    } catch (error) {
        console.error('Failed to parse motion events JSON data:', error);
    }

    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    const csrfToken = csrfMeta ? csrfMeta.content : '';
    const slider = document.getElementById('timeline');
    const player = document.getElementById('player');
    const source = document.getElementById('source');
    const videoLoadingOverlay = document.getElementById('video-loading-overlay');
    const filenameLabel = document.getElementById('selected-filename');
    const playPauseBtn = document.getElementById('btn-play-pause');
    const playIcon = document.getElementById('play-pause-icon-play');
    const pauseIcon = document.getElementById('play-pause-icon-pause');
    const prevBtn = document.getElementById('btn-prev');
    const nextBtn = document.getElementById('btn-next');
    const speedSelect = document.getElementById('playback-speed');
    const recordingsContainer = document.getElementById('recordings-list-container');
    const archiveCountBadge = document.getElementById('archive-count-badge');
    const motionEventsContainer = document.getElementById('motion-events-container');
    const motionCountBadge = document.getElementById('motion-count-badge');
    const liveFeedImg = document.getElementById('live-feed-image');
    const liveAudio = document.getElementById('live-audio');
    const audioToggle = document.getElementById('btn-live-audio');
    const audioStatus = document.getElementById('audio-status-text');
    const cameraOfflineMsg = document.getElementById('camera-offline-msg');
    const zoneCanvas = document.getElementById('zone-canvas');
    const motionToggle = document.getElementById('motion-enabled-toggle');
    const motionSection = document.getElementById('motion-config-section');
    const sensitivityInput = document.getElementById('motion-sensitivity');
    const sensitivityValue = document.getElementById('motion-sensitivity-val');
    const zoneReadout = document.getElementById('motion-zone-readout');
    const editZoneBtn = document.getElementById('btn-edit-zone');
    const saveZoneBtn = document.getElementById('btn-save-zone');
    const resetZoneBtn = document.getElementById('btn-reset-zone');
    const timelapseBtn = document.getElementById('btn-timelapse');
    const timelapseBtnText = document.getElementById('timelapse-btn-text');
    const timelapseBtnIcon = document.getElementById('timelapse-btn-icon');
    const smtpToggleBtn = document.getElementById('btn-toggle-smtp');
    const smtpPanel = document.getElementById('smtp-config-panel');
    const smtpSaveBtn = document.getElementById('btn-save-smtp');
    const storagePercentText = document.getElementById('storage-percentage-text');
    const storageBar = document.getElementById('storage-progress');
    const maxStorageLabel = document.getElementById('max-storage-label');
    const usedStorageLabel = document.getElementById('used-storage-label');
    const availStorageLabel = document.getElementById('avail-storage-label');
    const recCountVal = document.getElementById('recording-count-val');
    const timelapseCountVal = document.getElementById('timelapse-count-val');

    function formatTime(seconds) {
        if (!Number.isFinite(seconds)) return '00:00:00';
        const hrs = Math.floor(seconds / 3600);
        const mins = Math.floor((seconds % 3600) / 60);
        const secs = Math.floor(seconds % 60);
        return `${hrs.toString().padStart(2, '0')}:${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
    }

    function parseClipTime(name) {
        const match = name.match(/^(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})/);
        if (!match) return null;
        const [, year, month, day, hour, minute, second] = match;
        return new Date(`${year}-${month}-${day}T${hour}:${minute}:${second}`);
    }

    function formatClipName(name) {
        const date = parseClipTime(name);
        if (!date) return name || 'No clip selected';
        return date.toLocaleString([], {
            year: 'numeric',
            month: 'short',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit'
        });
    }

    function setText(id, value) {
        const el = document.getElementById(id);
        if (el) el.textContent = value;
    }

    function setPlaybackButtonState() {
        const isPlaying = !isLiveMode && !player.paused && !player.ended;
        if (playPauseBtn) playPauseBtn.disabled = isLiveMode || !recordings.length;
        if (playIcon) playIcon.style.display = isPlaying ? 'none' : 'block';
        if (pauseIcon) pauseIcon.style.display = isPlaying ? 'block' : 'none';
    }

    function setVideoLoading(isLoading, text = 'Loading recording...') {
        if (!videoLoadingOverlay) return;
        const label = videoLoadingOverlay.querySelector('span:last-child');
        if (label) label.textContent = text;
        videoLoadingOverlay.style.display = isLoading ? 'flex' : 'none';
    }

    function startPlayer() {
        return player.play()
            .then(setPlaybackButtonState)
            .catch(error => {
                console.warn('Playback start failed:', error);
                setPlaybackButtonState();
            });
    }

    function revealPlaybackFrame(shouldPlay) {
        let revealed = false;
        const reveal = () => {
            if (revealed) return;
            revealed = true;
            player.style.visibility = 'visible';
            liveFeedImg.style.display = 'none';
            setVideoLoading(false);
            if (shouldPlay) startPlayer();
            else setPlaybackButtonState();
        };

        if ('requestVideoFrameCallback' in player) {
            player.requestVideoFrameCallback(reveal);
            setTimeout(reveal, 800);
        } else if (player.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
            reveal();
        } else {
            player.addEventListener('canplay', reveal, { once: true });
            setTimeout(reveal, 800);
        }
    }

    function timelineMax() {
        const startMs = timelineStartMs();
        if (startMs === null) return 0;
        return Math.max(0, (Date.now() - startMs) / 1000);
    }

    function recordingTimeValue(name) {
        const date = parseClipTime(name);
        return date ? date.getTime() : 0;
    }

    function timelineRecordings() {
        return [...recordings].sort((a, b) => recordingTimeValue(a) - recordingTimeValue(b));
    }

    function timelineStartMs() {
        const first = timelineRecordings()[0];
        return first ? recordingTimeValue(first) : null;
    }

    function timelineTargetMs(value) {
        const startMs = timelineStartMs();
        return startMs === null ? null : startMs + (value * 1000);
    }

    function timelineLabelForValue(value) {
        const max = timelineMax();
        if (!recordings.length || value >= max - 0.2) return 'Live';
        const targetMs = timelineTargetMs(value);
        return targetMs === null ? 'No clip' : new Date(targetMs).toLocaleString([], {
            year: 'numeric',
            month: 'short',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit'
        });
    }

    function setTimelineBounds(preserveValue = false) {
        const max = timelineMax();
        const previousValue = parseFloat(slider.value);
        slider.min = '0';
        slider.max = String(max);
        slider.step = '0.1';
        slider.disabled = !recordings.length;
        if (!recordings.length) {
            slider.value = '0';
            setText('timeline-earliest', 'No Clips');
            setText('timeline-current-label', 'No clip');
            setText('timeline-latest', 'Live');
            return;
        }
        const first = timelineRecordings()[0];
        setText('timeline-earliest', formatClipName(first));
        setText('timeline-latest', 'Live');
        if (isLiveMode || !preserveValue || !Number.isFinite(previousValue)) {
            slider.value = String(max);
        } else {
            slider.value = String(Math.min(previousValue, max));
        }
        setText('timeline-current-label', timelineLabelForValue(parseFloat(slider.value)));
    }

    function findClipForTimelineValue(value) {
        const targetMs = timelineTargetMs(value);
        if (targetMs === null) return null;
        const ordered = timelineRecordings();
        for (const file of ordered) {
            const startMs = recordingTimeValue(file);
            const endMs = startMs + 30000;
            if (targetMs >= startMs && targetMs < endMs) {
                return {
                    index: recordings.indexOf(file),
                    offset: Math.max(0, (targetMs - startMs) / 1000)
                };
            }
        }
        return null;
    }

    function recordingIndexToTimelineValue(index) {
        const file = recordings[index];
        if (!file) return timelineMax();
        const startMs = timelineStartMs();
        const fileMs = recordingTimeValue(file);
        if (startMs === null || !fileMs) return timelineMax();
        return Math.max(0, (fileMs - startMs) / 1000);
    }

    function setLiveMode() {
        isLiveMode = true;
        videoStartTime = null;
        currentIndex = 0;
        currentClipStartOffset = 0;
        player.pause();
        source.removeAttribute('src');
        player.removeAttribute('src');
        player.load();
        player.style.display = 'none';
        player.style.visibility = 'visible';
        setVideoLoading(false);
        liveFeedImg.style.display = cameraOfflineMsg.style.display === 'flex' ? 'none' : 'block';
        filenameLabel.textContent = 'Live';
        setTimelineBounds();
        setText('timeline-current-label', 'Live');
        prevBtn.disabled = !recordings.length;
        nextBtn.disabled = true;
        setPlaybackButtonState();
        recordingsContainer.querySelectorAll('.recording-list-item').forEach(item => {
            item.classList.remove('active');
        });
    }

    function playIndex(index, autoplay = true, startOffset = 0) {
        if (!recordings.length || index < 0 || index >= recordings.length) return;
        isLiveMode = false;
        currentIndex = index;
        currentClipStartOffset = Math.max(0, startOffset);
        const useSeekSegment = currentClipStartOffset > 0.05;
        pendingStartOffset = useSeekSegment ? 0 : currentClipStartOffset;
        pendingAutoplay = autoplay;
        const file = recordings[currentIndex];
        videoStartTime = parseClipTime(file);
        source.src = useSeekSegment
            ? `/recordings_seek/${encodeURIComponent(file)}?t=${encodeURIComponent(currentClipStartOffset.toFixed(2))}`
            : `/recordings/${encodeURIComponent(file)}`;
        source.type = 'video/mp4';
        liveFeedImg.style.display = cameraOfflineMsg.style.display === 'flex' ? 'none' : 'block';
        player.style.display = 'block';
        player.style.visibility = 'hidden';
        setVideoLoading(true);
        cameraOfflineMsg.style.display = 'none';
        player.load();
        player.playbackRate = parseFloat(speedSelect.value);
        filenameLabel.textContent = formatClipName(file);
        slider.value = String(recordingIndexToTimelineValue(currentIndex));
        setText('timeline-current-label', formatClipName(file));

        recordingsContainer.querySelectorAll('.recording-list-item').forEach((item, idx) => {
            item.classList.toggle('active', idx === currentIndex);
            if (idx === currentIndex) item.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        });

        prevBtn.disabled = previousChronologicalIndex(currentIndex) === null;
        nextBtn.disabled = false;
        setPlaybackButtonState();
    }

    function applyPendingOffsetAndMaybePlay() {
        const duration = Number.isFinite(player.duration) ? player.duration : 30;
        const targetTime = Math.min(pendingStartOffset, Math.max(0, duration - 0.1));
        const shouldPlay = pendingAutoplay;
        pendingStartOffset = 0;
        pendingAutoplay = false;
        if (shouldPlay) {
            if (targetTime > 0.05) {
                player.addEventListener('seeked', () => revealPlaybackFrame(true), { once: true });
                player.currentTime = targetTime;
            } else {
                player.currentTime = 0;
                revealPlaybackFrame(true);
            }
        } else {
            player.currentTime = targetTime;
            revealPlaybackFrame(false);
        }
    }

    function nextChronologicalIndex(index) {
        const file = recordings[index];
        const ordered = timelineRecordings();
        const position = ordered.indexOf(file);
        if (position === -1 || position >= ordered.length - 1) return null;
        const nextFile = ordered[position + 1];
        const nextIndex = recordings.indexOf(nextFile);
        return nextIndex === -1 ? null : nextIndex;
    }

    function previousChronologicalIndex(index) {
        const file = recordings[index];
        const ordered = timelineRecordings();
        const position = ordered.indexOf(file);
        if (position <= 0) return null;
        const previousFile = ordered[position - 1];
        const previousIndex = recordings.indexOf(previousFile);
        return previousIndex === -1 ? null : previousIndex;
    }

    function playTimelineValue(value) {
        const max = timelineMax();
        if (!recordings.length || value >= max - 0.2) {
            setLiveMode();
            return;
        }
        const match = findClipForTimelineValue(value);
        if (!match || match.index < 0) {
            setLiveMode();
            return;
        }
        playIndex(match.index, true, match.offset);
    }

    function renderRecordingsList() {
        recordingsContainer.replaceChildren();
        archiveCountBadge.textContent = `${recordings.length} Clips`;
        if (!recordings.length) {
            const empty = document.createElement('div');
            empty.className = 'no-recordings';
            empty.textContent = 'No recorded clips found.';
            recordingsContainer.appendChild(empty);
            return;
        }

        recordings.forEach((filename, index) => {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'recording-list-item';
            item.classList.toggle('active', !isLiveMode && index === currentIndex);
            item.addEventListener('click', () => playIndex(index));

            const info = document.createElement('span');
            info.className = 'rec-info';
            const time = document.createElement('span');
            time.className = 'rec-time';
            time.textContent = formatClipName(filename);
            const detail = document.createElement('span');
            detail.className = 'rec-date';
            detail.textContent = filename.endsWith('.mov') ? 'MOV archive' : 'MP4 archive';
            info.append(time, detail);

            const indicator = document.createElement('span');
            indicator.className = 'rec-play-indicator';
            indicator.textContent = 'Play';
            item.append(info, indicator);
            recordingsContainer.appendChild(item);
        });
    }

    function renderMotionEvents() {
        if (!motionEventsContainer) return;
        motionEventsContainer.replaceChildren();
        if (motionCountBadge) motionCountBadge.textContent = `${motionEvents.length} Events`;
        if (!motionEvents.length) {
            const empty = document.createElement('div');
            empty.className = 'no-recordings';
            empty.textContent = 'No motion events found.';
            motionEventsContainer.appendChild(empty);
            return;
        }

        motionEvents.forEach(event => {
            const item = document.createElement(event.video ? 'a' : 'div');
            item.className = 'motion-event-item';
            if (event.video) {
                item.href = `/motions/${encodeURIComponent(event.video)}`;
                item.target = '_blank';
                item.rel = 'noopener';
            }

            const img = document.createElement('img');
            img.src = `/motions/${encodeURIComponent(event.snapshot)}`;
            img.alt = event.label || 'Motion detected';

            const meta = document.createElement('span');
            meta.className = 'motion-event-meta';
            meta.textContent = event.video ? 'View clip' : 'Recording clip...';

            item.append(img, meta);
            motionEventsContainer.appendChild(item);
        });
    }

    function updateStatsUI(stats) {
        if (!stats) return;
        const percent = stats.storage_percent || 0;
        if (storagePercentText) storagePercentText.textContent = `${percent}%`;
        if (storageBar) {
            storageBar.style.width = `${percent}%`;
            storageBar.className = 'progress-bar';
            if (percent > 90) storageBar.classList.add('danger');
            else if (percent > 75) storageBar.classList.add('warning');
        }
        if (maxStorageLabel) maxStorageLabel.textContent = stats.storage_max_gb;
        if (usedStorageLabel) usedStorageLabel.textContent = Number(stats.storage_used_gb || 0).toFixed(2);
        if (availStorageLabel) availStorageLabel.textContent = Math.max(0, stats.storage_max_gb - stats.storage_used_gb).toFixed(2);
        if (recCountVal) recCountVal.textContent = stats.recording_count;
        if (timelapseCountVal) timelapseCountVal.textContent = stats.timelapse_frame_count;
        if (audioStatus) {
            audioStatus.textContent = stats.audio_enabled
                ? (stats.recording_audio_available ? `Audio ready: ${stats.audio_input_format}:${stats.audio_device}` : 'Audio unavailable')
                : 'Audio disabled';
        }

        if (Array.isArray(stats.motion_events) && stats.motion_events.map(event => event.snapshot).join('|') !== motionEvents.map(event => event.snapshot).join('|')) {
            motionEvents = stats.motion_events;
            renderMotionEvents();
        }

        if (Array.isArray(stats.recordings) && stats.recordings.join('|') !== recordings.join('|')) {
            const selected = isLiveMode ? null : recordings[currentIndex];
            const selectedOffset = isLiveMode ? 0 : player.currentTime;
            recordings = stats.recordings;
            setTimelineBounds(true);
            renderRecordingsList();
            if (isLiveMode || !selected || !recordings.includes(selected)) {
                setLiveMode();
            } else {
                playIndex(recordings.indexOf(selected), false, selectedOffset);
            }
        }
    }

    function fetchStats() {
        fetch('/api/stats')
            .then(res => {
                if (!res.ok) throw new Error('Stats request failed');
                return res.json();
            })
            .then(updateStatsUI)
            .catch(error => console.warn('Failed to fetch dashboard stats:', error));
    }

    function setMotionEnabledUI(enabled) {
        motionSection.classList.toggle('is-disabled', !enabled);
    }

    function zoneLabel(zone) {
        if (isFullFrameZone(zone)) {
            return 'Entire frame';
        }
        return `${zone[0]}%, ${zone[1]}% to ${zone[2]}%, ${zone[3]}%`;
    }

    function isFullFrameZone(zone) {
        return !zone || zone.length !== 4 || (zone[0] === 0 && zone[1] === 0 && zone[2] === 100 && zone[3] === 100);
    }

    function canvasPoint(event) {
        const rect = zoneCanvas.getBoundingClientRect();
        return {
            x: Math.max(0, Math.min(rect.width, event.clientX - rect.left)),
            y: Math.max(0, Math.min(rect.height, event.clientY - rect.top)),
            width: rect.width,
            height: rect.height
        };
    }

    function zoneToCanvas(zone) {
        const rect = zoneCanvas.getBoundingClientRect();
        return {
            x: rect.width * zone[0] / 100,
            y: rect.height * zone[1] / 100,
            w: rect.width * (zone[2] - zone[0]) / 100,
            h: rect.height * (zone[3] - zone[1]) / 100
        };
    }

    function drawZone() {
        if (!zoneCanvas) return;
        const rect = zoneCanvas.getBoundingClientRect();
        zoneCanvas.width = rect.width;
        zoneCanvas.height = rect.height;
        const ctx = zoneCanvas.getContext('2d');
        ctx.clearRect(0, 0, zoneCanvas.width, zoneCanvas.height);
        const zone = draftZone || (motionConfig ? motionConfig.zone : null);
        if (!zone || (!zoneCanvas.classList.contains('is-editing') && isFullFrameZone(zone))) return;
        const box = zoneToCanvas(zone);
        ctx.fillStyle = 'rgba(59, 130, 246, 0.16)';
        ctx.strokeStyle = '#60a5fa';
        ctx.lineWidth = 2;
        ctx.fillRect(box.x, box.y, box.w, box.h);
        ctx.strokeRect(box.x, box.y, box.w, box.h);
    }

    function enableZoneEditing(enabled) {
        zoneCanvas.classList.toggle('is-editing', enabled);
        const currentZone = motionConfig ? motionConfig.zone : null;
        zoneCanvas.style.display = enabled || !isFullFrameZone(currentZone) ? 'block' : 'none';
        saveZoneBtn.style.display = enabled ? 'inline-flex' : 'none';
        editZoneBtn.textContent = enabled ? 'Cancel' : 'Edit Zone';
        if (!enabled) draftZone = null;
        drawZone();
    }

    function saveMotionConfig(partial) {
        return fetch('/api/motion_config', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken
            },
            body: JSON.stringify(partial)
        })
            .then(res => {
                if (!res.ok) throw new Error('Motion config save failed');
                return res.json();
            })
            .then(() => loadMotionConfig());
    }

    function loadMotionConfig() {
        return fetch('/api/motion_config')
            .then(res => {
                if (!res.ok) throw new Error('Motion config load failed');
                return res.json();
            })
            .then(config => {
                motionConfig = config;
                draftZone = null;
                motionToggle.checked = !!config.enabled;
                sensitivityInput.value = config.sensitivity || 20;
                sensitivityValue.textContent = sensitivityInput.value;
                if (config.smtp) {
                    document.getElementById('smtp-server').value = config.smtp.host || '';
                    document.getElementById('smtp-port').value = config.smtp.port || 587;
                    document.getElementById('smtp-sender').value = config.smtp.sender || '';
                    document.getElementById('smtp-password').value = config.smtp.password === '••••••••' ? '' : (config.smtp.password || '');
                    document.getElementById('smtp-receiver').value = config.smtp.receiver || '';
                }
                zoneReadout.textContent = zoneLabel(config.zone);
                setMotionEnabledUI(!!config.enabled);
                zoneCanvas.style.display = isFullFrameZone(config.zone) ? 'none' : 'block';
                drawZone();
            })
            .catch(error => console.warn('Failed to load motion configuration:', error));
    }

    slider.addEventListener('input', () => {
        isScrubbingTimeline = true;
        const value = parseFloat(slider.value);
        setText('timeline-current-label', timelineLabelForValue(value));
    });
    slider.addEventListener('change', () => {
        isScrubbingTimeline = false;
        playTimelineValue(parseFloat(slider.value));
    });
    prevBtn.addEventListener('click', () => {
        if (isLiveMode) {
            const ordered = timelineRecordings();
            const latest = ordered[ordered.length - 1];
            if (latest) playIndex(recordings.indexOf(latest));
        } else {
            const previousIndex = previousChronologicalIndex(currentIndex);
            if (previousIndex !== null) playIndex(previousIndex);
        }
    });
    nextBtn.addEventListener('click', () => {
        if (isLiveMode) return;
        const nextIndex = nextChronologicalIndex(currentIndex);
        if (nextIndex === null) setLiveMode();
        else playIndex(nextIndex);
    });
    speedSelect.addEventListener('change', () => {
        player.playbackRate = parseFloat(speedSelect.value);
    });
    playPauseBtn.addEventListener('click', () => {
        if (isLiveMode) return;
        if (player.paused || player.ended) {
            startPlayer();
        } else {
            player.pause();
            setPlaybackButtonState();
        }
    });

    player.addEventListener('loadedmetadata', () => {
        applyPendingOffsetAndMaybePlay();
    });
    player.addEventListener('play', setPlaybackButtonState);
    player.addEventListener('pause', setPlaybackButtonState);
    player.addEventListener('waiting', () => {
        if (!isLiveMode) setVideoLoading(true, 'Buffering recording...');
    });
    player.addEventListener('stalled', () => {
        if (!isLiveMode) setVideoLoading(true, 'Loading recording...');
    });
    player.addEventListener('error', () => {
        if (!isLiveMode) setVideoLoading(true, 'Recording failed to load');
        setPlaybackButtonState();
    });
    player.addEventListener('timeupdate', () => {
        if (isLiveMode || isScrubbingTimeline) return;
        const value = recordingIndexToTimelineValue(currentIndex) + currentClipStartOffset + player.currentTime;
        slider.max = String(timelineMax());
        slider.value = String(Math.min(value, timelineMax()));
        setText('timeline-current-label', timelineLabelForValue(parseFloat(slider.value)));
    });
    player.addEventListener('ended', () => {
        const nextIndex = nextChronologicalIndex(currentIndex);
        if (nextIndex === null) {
            setLiveMode();
        } else {
            playIndex(nextIndex, true, 0);
        }
    });

    audioToggle.addEventListener('click', () => {
        if (liveAudio.paused) {
            liveAudio.src = '/audio';
            liveAudio.play()
                .then(() => {
                    audioToggle.classList.add('is-active');
                    audioToggle.textContent = 'Mute Live Audio';
                })
                .catch(() => {
                    audioStatus.textContent = 'Audio unavailable';
                });
        } else {
            liveAudio.pause();
            liveAudio.removeAttribute('src');
            liveAudio.load();
            audioToggle.classList.remove('is-active');
            audioToggle.textContent = 'Enable Live Audio';
        }
    });
    liveAudio.addEventListener('error', () => {
        audioStatus.textContent = 'Audio unavailable';
        audioToggle.classList.remove('is-active');
        audioToggle.textContent = 'Enable Live Audio';
    });

    liveFeedImg.addEventListener('error', () => {
        if (isLiveMode) {
            liveFeedImg.style.display = 'none';
            cameraOfflineMsg.style.display = 'flex';
        }
        setText('system-status-text', 'Camera Offline');
        const systemDot = document.getElementById('system-status-dot');
        if (systemDot) systemDot.classList.remove('pulsing');
    });

    motionToggle.addEventListener('change', () => {
        setMotionEnabledUI(motionToggle.checked);
        saveMotionConfig({ enabled: motionToggle.checked });
    });
    sensitivityInput.addEventListener('input', () => {
        sensitivityValue.textContent = sensitivityInput.value;
    });
    sensitivityInput.addEventListener('change', () => {
        saveMotionConfig({ sensitivity: parseInt(sensitivityInput.value, 10) });
    });
    editZoneBtn.addEventListener('click', () => {
        enableZoneEditing(!zoneCanvas.classList.contains('is-editing'));
    });
    resetZoneBtn.addEventListener('click', () => {
        saveMotionConfig({ zone: [0, 0, 100, 100] });
        enableZoneEditing(false);
    });
    saveZoneBtn.addEventListener('click', () => {
        if (draftZone) saveMotionConfig({ zone: draftZone });
        enableZoneEditing(false);
    });
    zoneCanvas.addEventListener('pointerdown', event => {
        if (!zoneCanvas.classList.contains('is-editing')) return;
        isDrawingZone = true;
        zoneStart = canvasPoint(event);
        zoneCanvas.setPointerCapture(event.pointerId);
    });
    zoneCanvas.addEventListener('pointermove', event => {
        if (!isDrawingZone || !zoneStart) return;
        const point = canvasPoint(event);
        const x1 = Math.min(zoneStart.x, point.x) / point.width * 100;
        const y1 = Math.min(zoneStart.y, point.y) / point.height * 100;
        const x2 = Math.max(zoneStart.x, point.x) / point.width * 100;
        const y2 = Math.max(zoneStart.y, point.y) / point.height * 100;
        draftZone = [x1, y1, x2, y2].map(value => Math.round(value * 100) / 100);
        zoneReadout.textContent = zoneLabel(draftZone);
        drawZone();
    });
    zoneCanvas.addEventListener('pointerup', event => {
        isDrawingZone = false;
        zoneCanvas.releasePointerCapture(event.pointerId);
    });
    window.addEventListener('resize', drawZone);

    smtpToggleBtn.addEventListener('click', () => {
        const isOpen = smtpPanel.style.display === 'flex';
        smtpPanel.style.display = isOpen ? 'none' : 'flex';
    });
    smtpSaveBtn.addEventListener('click', () => {
        const smtp = {
            host: document.getElementById('smtp-server').value.trim(),
            port: parseInt(document.getElementById('smtp-port').value || '587', 10),
            sender: document.getElementById('smtp-sender').value.trim(),
            receiver: document.getElementById('smtp-receiver').value.trim()
        };
        const password = document.getElementById('smtp-password').value;
        if (password) smtp.password = password;
        smtpSaveBtn.disabled = true;
        saveMotionConfig({ smtp }).finally(() => {
            smtpSaveBtn.disabled = false;
        });
    });

    timelapseBtn.addEventListener('click', () => {
        timelapseBtn.disabled = true;
        timelapseBtnText.textContent = 'Rendering...';
        const originalIcon = timelapseBtnIcon.innerHTML;
        timelapseBtnIcon.innerHTML = '<span class="spinner"></span>';
        fetch('/download_timelapse')
            .then(res => {
                if (!res.ok) {
                    return res.text().then(text => {
                        throw new Error(text || 'Timelapse render failed');
                    });
                }
                return res.blob();
            })
            .then(blob => {
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `timelapse_${new Date().toISOString().slice(0, 10)}.mp4`;
                document.body.appendChild(a);
                a.click();
                URL.revokeObjectURL(url);
                a.remove();
            })
            .catch(error => alert(error.message || 'Failed to render timelapse.'))
            .finally(() => {
                timelapseBtn.disabled = false;
                timelapseBtnText.textContent = 'Timelapse';
                timelapseBtnIcon.innerHTML = originalIcon;
            });
    });

    renderRecordingsList();
    renderMotionEvents();
    slider.max = timelineMax();
    setLiveMode();
    loadMotionConfig();
    fetchStats();
    setInterval(fetchStats, 30000);
    setInterval(() => {
        if (isLiveMode) {
            setTimelineBounds();
        } else {
            slider.max = String(timelineMax());
        }
    }, 1000);
});
