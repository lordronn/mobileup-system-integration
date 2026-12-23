package ru.mobileup.emulator;

class ApiException extends RuntimeException {
    final int status;
    final String code;

    ApiException(int status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }

    static ApiException validation() {
        return new ApiException(400, "INVALID_REQUEST", "Некорректные параметры запроса");
    }
}
