document.addEventListener('DOMContentLoaded', () => {
    const storagePercentText = document.getElementById('storage-percentage-text');
    const storageBar = document.getElementById('storage-progress');
    const maxStorageLabel = document.getElementById('max-storage-label');
    const usedStorageLabel = document.getElementById('used-storage-label');
    const availStorageLabel = document.getElementById('avail-storage-label');
    const recCountVal = document.getElementById('recording-count-val');
    const timelapseCountVal = document.getElementById('timelapse-count-val');
    const motionCountVal = document.getElementById('motion-count-val');

    function updateStats(stats) {
        if (!stats) return;
        const percent = stats.storage_percent || 0;
        storagePercentText.textContent = `${percent}%`;
        storageBar.style.width = `${percent}%`;
        storageBar.className = 'progress-bar';
        if (percent > 90) storageBar.classList.add('danger');
        else if (percent > 75) storageBar.classList.add('warning');
        maxStorageLabel.textContent = stats.storage_max_gb;
        usedStorageLabel.textContent = Number(stats.storage_used_gb || 0).toFixed(2);
        availStorageLabel.textContent = Math.max(0, stats.storage_max_gb - stats.storage_used_gb).toFixed(2);
        recCountVal.textContent = stats.recording_count || 0;
        timelapseCountVal.textContent = stats.timelapse_frame_count || 0;
        motionCountVal.textContent = stats.motion_event_count || 0;
    }

    function fetchStats() {
        fetch('/api/stats')
            .then(res => {
                if (!res.ok) throw new Error('Stats request failed');
                return res.json();
            })
            .then(updateStats)
            .catch(error => console.warn('Failed to fetch stats:', error));
    }

    fetchStats();
    setInterval(fetchStats, 30000);
});
