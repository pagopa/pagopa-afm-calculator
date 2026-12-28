package it.gov.pagopa.afm.calculator.service;

import com.azure.data.tables.models.TableEntity;
import com.fasterxml.jackson.databind.ObjectMapper;
import it.gov.pagopa.afm.calculator.exception.AppError;
import it.gov.pagopa.afm.calculator.exception.AppException;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class IssuersServiceTest {

    private final IssuersService service =
            new IssuersService(null, new ObjectMapper());

    @Test
    void shouldFailWhenIssuerRangeConfigurationCannotBeDeserialized() {
        TableEntity invalidEntity = new TableEntity("partition", "invalid-row")
                .addProperty("LOW_RANGE", "not-a-number")
                .addProperty("HIGH_RANGE", "4030279999999999999")
                .addProperty("ABI", "1030");

        AppException exception = assertThrows(
                AppException.class,
                () -> service.deserializeIssuerRangeEntity(invalidEntity));

        assertEquals(AppError.ISSUER_RANGE_TABLE_CONFIGURATION_ERROR.httpStatus,
                exception.getHttpStatus());
        assertEquals("Could not deserialize issuer range table row invalid-row",
                exception.getMessage());
    }

    @Test
    void shouldFailWhenRequiredIssuerRangeConfigurationIsMissing() {
        TableEntity invalidEntity = new TableEntity("partition", "missing-abi")
                .addProperty("LOW_RANGE", "4030270000000000000")
                .addProperty("HIGH_RANGE", "4030279999999999999");

        AppException exception = assertThrows(
                AppException.class,
                () -> service.deserializeIssuerRangeEntity(invalidEntity));

        assertEquals("Could not deserialize issuer range table row missing-abi",
                exception.getMessage());
    }

    @Test
    void shouldFailWhenIssuerRangeIsInverted() {
        TableEntity invalidEntity = new TableEntity("partition", "inverted-range")
                .addProperty("LOW_RANGE", "4030279999999999999")
                .addProperty("HIGH_RANGE", "4030270000000000000")
                .addProperty("ABI", "1030");

        AppException exception = assertThrows(
                AppException.class,
                () -> service.deserializeIssuerRangeEntity(invalidEntity));

        assertEquals("Could not deserialize issuer range table row inverted-range",
                exception.getMessage());
    }
}
