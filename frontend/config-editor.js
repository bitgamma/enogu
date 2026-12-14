// Configuration editor logic

import { DOM, state } from './state.js';
import { loadConfig, saveConfig, refreshLLMModels as fetchModels, loadUpscaleModels } from './api.js';
import { showSuccess, showError, populateSelect } from './ui.js';

// Fill the upscale model select with the endpoint's edit-capable models, keeping a saved choice the endpoint no longer offers.
async function loadUpscaleModelOptions(savedModel) {
    const select = DOM.upscaleModel;
    select.innerHTML = '';

    try {
        (await loadUpscaleModels()).forEach((name) => select.appendChild(new Option(name, name)));
    } catch (err) {
        console.error('Failed to load edit models:', err);
    }

    if (savedModel && !Array.from(select.options).some((option) => option.value === savedModel)) {
        select.appendChild(new Option(savedModel, savedModel));
    }
    if (savedModel) {
        select.value = savedModel;
    }
}

export async function loadConfigView() {
    try {
        const providers = await loadConfig();

        state.currentConfig = providers;
        DOM.llmEndpoint.value = providers.llm_endpoint || '';
        DOM.llmApiKey.value = providers.llm_apikey || '';
        DOM.llmSystemPrompt.value = providers.system_prompt || '';
        await refreshLLMModels();
        if (providers.llm_model) {
            DOM.llmModel.value = providers.llm_model;
        }
        await loadUpscaleModelOptions(providers.upscale_model);

        const factorSelect = DOM.upscaleFactor;
        const savedFactor = providers.upscale_factor ? String(providers.upscale_factor) : '';
        if (savedFactor && !Array.from(factorSelect.options).some((option) => option.value === savedFactor)) {
            factorSelect.appendChild(new Option(savedFactor, savedFactor));
        }
        if (savedFactor) {
            factorSelect.value = savedFactor;
        }
    } catch (err) {
        console.error('Failed to load config:', err);
        showError('Failed to load configuration. Please refresh the page.');
    }
}

export async function saveConfigView() {
    const llmEndpoint = DOM.llmEndpoint.value.trim();
    const llmApiKey = DOM.llmApiKey.value.trim();
    const llmModel = DOM.llmModel.value;
    const llmSystemPrompt = DOM.llmSystemPrompt.value.trim();
    const upscaleModel = DOM.upscaleModel.value;
    const upscaleFactor = parseFloat(DOM.upscaleFactor.value);
    
    if (!llmEndpoint || !llmApiKey || !llmModel) {
        showError('All fields are required');
        return;
    }
    
    const newConfig = {
        providers: {
            llm_endpoint: llmEndpoint,
            llm_apikey: llmApiKey,
            llm_model: llmModel,
            system_prompt: llmSystemPrompt,
            upscale_model: upscaleModel,
            upscale_factor: upscaleFactor
        }
    };
    
    try {
        const response = await saveConfig(newConfig);
        
        if (response.ok) {
            state.currentConfig = newConfig.providers;
            showSuccess('Configuration saved successfully!');
        } else {
            const error = await response.json();
            showError(error.detail || 'Failed to save configuration');
        }
    } catch (err) {
        console.error('Failed to save config:', err);
        showError('Failed to save configuration. Please try again.');
    }
}

/**
 * Refresh LLM models and update the model select.
 * @returns {Promise<void>}
 */
export async function refreshLLMModels() {
    const modelSelect = DOM.llmModel;
    
    if (state.modelsLoading) return;
    state.modelsLoading = true;
    modelSelect.innerHTML = '<option value="">Loading models...</option>';
    DOM.refreshModelsBtn.disabled = true;
    DOM.refreshModelsBtn.textContent = 'Loading...';
    
    try {
        const models = await fetchModels();
        state.availableLLMModels.length = 0;
        state.availableLLMModels.push(...models);
        modelSelect.innerHTML = '';
        if (state.availableLLMModels.length > 0) {
            const modelOptions = state.availableLLMModels.map(m => ({name: m}));
            populateSelect(modelSelect, modelOptions);
        } else {
            modelSelect.innerHTML = '<option value="">No models found</option>';
        }
    } catch (err) {
        console.error('Failed to fetch LLM models:', err);
        DOM.llmModel.innerHTML = '<option value="">Failed to load models</option>';
        showError('Failed to load LLM models. Check the LLM endpoint.');
    } finally {
        state.modelsLoading = false;
        DOM.refreshModelsBtn.disabled = false;
        DOM.refreshModelsBtn.textContent = 'Refresh Models';
    }
}

