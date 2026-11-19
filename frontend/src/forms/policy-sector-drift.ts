import { z } from 'zod';
import { isValidDecimalSyntax } from '@/pages/policy-form';

export const policySectorDriftSchema = z.object({
  max_sector_drift_pp: z
    .string()
    .nullable()
    .superRefine((value, context) => {
      if (value !== null && value.trim() && !isValidDecimalSyntax(value)) {
        context.addIssue({
          code: 'custom',
          message: 'Maximum sector drift must be an exact decimal string or blank (null).',
        });
      }
    }),
});

export type PolicySectorDriftFormValues = z.infer<typeof policySectorDriftSchema>;
