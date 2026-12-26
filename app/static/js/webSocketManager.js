import { AdventureStateManager } from './adventureStateManager.js';

const LOADER_STEP_CRAFTING_STORY = 2;

export class WebSocketManager {
    constructor(authManager) {
        this.authManager = authManager;
        this.stateManager = new AdventureStateManager();
        this.maxReconnectAttempts = 5;
        this.baseDelayMs = 1000;
        this.maxDelayMs = 30000;
        this.reset();
    }

    reset() {
        this.connection = null;
        this.reconnectAttempts = 0;
        this.pendingReconnect = null;
        this.adventureId = null;
        this.adventureIdToResume = null;
        this.pendingStart = null;
    }

    getWebSocketUrl() {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';

        let storyCategory = 'unknown';
        let lessonTopic = 'unknown';

        if (this.adventureIdToResume) {
            storyCategory = sessionStorage.getItem('resume_story_category') || 'unknown';
            lessonTopic = sessionStorage.getItem('resume_lesson_topic') || 'unknown';
        } else {
            const storyCategoryEl = document.getElementById('storyCategory');
            const lessonTopicEl = document.getElementById('lessonTopic');
            storyCategory = storyCategoryEl ? storyCategoryEl.value : 'unknown';
            lessonTopic = lessonTopicEl ? lessonTopicEl.value : 'unknown';
        }

        const clientUuid = this.stateManager.getClientUuid();

        const encodedStoryCategory = encodeURIComponent(storyCategory);
        const encodedLessonTopic = encodeURIComponent(lessonTopic);
        const encodedClientUuid = encodeURIComponent(clientUuid);

        let url = `${protocol}//${window.location.host}/ws/story/${encodedStoryCategory}/${encodedLessonTopic}?client_uuid=${encodedClientUuid}`;

        if (this.authManager.accessToken) {
            url += `&token=${encodeURIComponent(this.authManager.accessToken)}`;
        }

        if (this.adventureIdToResume) {
            url += `&resume_adventure_id=${encodeURIComponent(this.adventureIdToResume)}`;
        }

        // First-touch UTM/referrer tags (set by attribution.js) for new-adventure telemetry
        if (typeof window.getAttributionQuery === 'function') {
            url += window.getAttributionQuery();
        }

        return url;
    }

    setAdventureId(id) {
        this.adventureId = id;
        this.pendingStart = null;
    }

    getAdventureId() {
        return this.adventureId;
    }

    calculateBackoff() {
        return Math.min(
            this.baseDelayMs * Math.pow(2, this.reconnectAttempts),
            this.maxDelayMs
        );
    }

    reconnect() {
        const connection = this.connection;
        if (this.pendingReconnect) return this.pendingReconnect;
        if (!connection || connection.readyState === WebSocket.CONNECTING || this.pendingStart?.failed) return;

        // An unclean close, a choice and a loader retry can all land in one backoff.
        const attempt = this.reconnectAfterDelay(connection).finally(() => {
            if (this.pendingReconnect === attempt) this.pendingReconnect = null;
        });
        this.pendingReconnect = attempt;
        return attempt;
    }

    async reconnectAfterDelay(connection) {
        const exhausted = this.reconnectAttempts >= this.maxReconnectAttempts;
        if (exhausted || (!this.adventureIdToResume && !this.stateManager.loadState())) {
            const { hideLoader, showReaderRecovery } = await import('./uiManager.js');
            if (this.connection !== connection) return;
            hideLoader();
            showReaderRecovery(exhausted
                ? 'Unable to reconnect after multiple attempts. Return home to check your saved progress.'
                : 'Unable to recover story state. Return home to check your saved progress.');
            return;
        }

        const delay = this.calculateBackoff();
        await new Promise(resolve => setTimeout(resolve, delay));
        if (this.connection !== connection || this.pendingStart?.failed) return;

        const websocketUrl = this.getWebSocketUrl();
        try {
            this.connection = new WebSocket(websocketUrl);
            // A loader timeout may replace an open but unresponsive socket.
            connection.close();
            if (window.appState) {
                window.appState.storyWebSocket = this.connection;
            }
            this.setupConnectionHandlers();
            this.reconnectAttempts++;
        } catch (e) {
            console.error("Error creating WebSocket during reconnect:", e);
            const { hideLoader } = await import('./uiManager.js');
            hideLoader();
        }
    }

    setupConnectionHandlers() {
        this.pendingReconnect = null;
        const savedState = this.stateManager.loadState();
        const connection = this.connection;
        this.pendingStart = null;
        const uiModulePromise = import('./uiManager.js');
        const stateModulePromise = import('./stateManager.js');

        connection.onopen = async () => {
            try {
                const uiModule = await uiModulePromise;
                const { manageState } = await stateModulePromise;
                if (this.connection !== connection || connection.readyState !== WebSocket.OPEN) return;
                this.reconnectAttempts = 0;
                const loaderFns = window.loaderFunctions || {};
                const setLoaderStep = uiModule.setLoaderStep || loaderFns.setLoaderStep || (() => {});

                setLoaderStep(LOADER_STEP_CRAFTING_STORY);

                if (this.adventureIdToResume) {
                    connection.send(JSON.stringify({
                        choice: 'resume_specific_adventure',
                        adventure_id_to_resume: this.adventureIdToResume
                    }));
                } else {
                    const storyCategoryEl = document.getElementById('storyCategory');
                    const lessonTopicEl = document.getElementById('lessonTopic');
                    const initialState = savedState || manageState('initialize', {
                        storyCategory: storyCategoryEl ? storyCategoryEl.value : (sessionStorage.getItem('resume_story_category') || ''),
                        lessonTopic: lessonTopicEl ? lessonTopicEl.value : (sessionStorage.getItem('resume_lesson_topic') || '')
                    });
                    // Only this connection has the server's pending creation ID.
                    this.pendingStart = {
                        message: JSON.stringify({ state: initialState, choice: 'start' }),
                        failed: false
                    };
                    connection.send(this.pendingStart.message);
                }
            } catch (error) {
                console.error('WebSocket open handler failed:', error);
                const uiModule = await uiModulePromise.catch(() => ({}));
                if (this.connection !== connection) return;
                const loaderFns = window.loaderFunctions || {};
                const showLoaderError = uiModule.showLoaderError || loaderFns.showLoaderError || (() => {});
                showLoaderError('Unable to start the adventure. Please try again.');
            }
        };

        connection.onclose = async (event) => {
            if (this.connection !== connection) return;
            if (this.pendingStart?.failed) {
                // A reconnect would use a new creation ID after an ambiguous save.
                const uiModule = await uiModulePromise;
                if (this.connection !== connection) return;
                uiModule.showReaderRecovery('The connection closed. Return home to check your saved progress.');
                return;
            }
            if (!event.wasClean) {
                console.error('WebSocket connection died unexpectedly. Code:', event.code, 'Reason:', event.reason);
                this.reconnect();
            } else {
                const uiModule = await uiModulePromise.catch(() => ({}));
                if (this.connection !== connection) return;
                const hideLoader = uiModule.hideLoader || (() => {});
                hideLoader();
            }
        };

        connection.onerror = async (error) => {
            if (this.connection !== connection || this.pendingStart?.failed) return;
            console.error('WebSocket Error: ', error);
            const uiModule = await uiModulePromise.catch(() => ({}));
            if (this.connection !== connection || this.pendingStart?.failed) return;
            const loaderFns = window.loaderFunctions || {};
            const showLoaderError = uiModule.showLoaderError || loaderFns.showLoaderError || (() => {});
            showLoaderError('Unable to connect. Please check your internet connection.');
        };

        connection.onmessage = async (event) => {
            const uiModule = await uiModulePromise;
            if (this.connection !== connection) return;
            uiModule.handleMessage(event);
        };
    }

    prepareInitialSaveRetry() {
        const start = this.pendingStart;
        if (!start) return null;

        const connection = this.connection;
        start.failed = true;
        return () => {
            if (this.pendingStart !== start || connection.readyState !== WebSocket.OPEN) return false;
            connection.send(start.message);
            return true;
        };
    }

    sendMessage(message) {
        if (this.connection && this.connection.readyState === WebSocket.OPEN) {
            this.connection.send(JSON.stringify(message));
        } else {
            console.error('WebSocket is not open. Message not sent:', message);
        }
    }
}
