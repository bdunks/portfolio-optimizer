import type { VariantProps } from 'class-variance-authority';
import { cva } from 'class-variance-authority';

export { default as Alert } from './Alert.vue';
export { default as AlertAction } from './AlertAction.vue';
export { default as AlertDescription } from './AlertDescription.vue';
export { default as AlertTitle } from './AlertTitle.vue';

export const alertVariants = cva(
  'grid gap-0.5 rounded-lg border px-2.5 py-2 text-left text-sm has-data-[slot=alert-action]:relative has-data-[slot=alert-action]:pr-18 has-[>svg]:grid-cols-[auto_1fr] has-[>svg]:gap-x-2 *:[svg]:row-span-2 *:[svg]:translate-y-0.5 *:[svg]:text-current *:[svg:not([class*=size-])]:size-4 group/alert relative w-full',
  {
    variants: {
      variant: {
        default: 'bg-card text-card-foreground',
        destructive:
          'bg-negative-surface text-negative-foreground *:data-[slot=alert-description]:text-inherit',
        positive:
          'bg-positive-surface text-positive-foreground *:data-[slot=alert-description]:text-inherit',
        negative:
          'bg-negative-surface text-negative-foreground *:data-[slot=alert-description]:text-inherit',
        warning:
          'bg-warning-surface text-warning-foreground *:data-[slot=alert-description]:text-inherit',
        info: 'bg-info-surface text-info-foreground *:data-[slot=alert-description]:text-inherit',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
);

export type AlertVariants = VariantProps<typeof alertVariants>;
