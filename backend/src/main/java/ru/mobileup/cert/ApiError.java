package ru.mobileup.cert;

class ApiError extends RuntimeException {
    final int status;
    final String code;

    ApiError(int status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }

    static ApiError invalid() {
        return new ApiError(400, "INVALID", "Проверьте состав и значения полей запроса.");
    }

    static ApiError missing() {
        return new ApiError(404, "NOT_FOUND", "Запись не найдена.");
    }

    static ApiError conflict() {
        return new ApiError(409, "CONFLICT", "Действие недоступно или данные изменились. Обновите страницу.");
    }

    static ApiError unauthorized() {
        return new ApiError(401, "UNAUTHORIZED", "Проверьте данные входа или войдите снова.");
    }
}
