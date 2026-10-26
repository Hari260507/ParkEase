async function apiRequest(url, options = {}) {
    const response = await fetch(url, {
        ...options,
        credentials: options.credentials || "same-origin",
        headers: { "Content-Type": "application/json", ...(options.headers || {}) }
    });
    let data;
    try {
        data = await response.json();
    } catch {
        const error = new Error("The server returned an invalid response.");
        error.status = response.status;
        throw error;
    }
    if (!response.ok) {
        const error = new Error(data.error || "Something went wrong.");
        error.status = response.status;
        throw error;
    }
    return data;
}
async function requireLogin() {
    try { return (await apiRequest("/api/me")).user; }
    catch (e) {
        if (e.status === 401) {
            location.href = "login.html";
            return null;
        }
        throw e;
    }
}
