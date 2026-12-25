import type { RouteRecordRaw } from 'vue-router';
import { enabled, refreshRecorder } from '@/services/debug-reads';

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    async beforeEnter(to) {
      const check = refreshRecorder();
      if (to.name === 'debug') await check;
    },
    component: () => import('@/layouts/MainLayout.vue'),
    children: [
      {
        path: '',
        name: 'overview',
        component: () => import('@/pages/IndexPage.vue'),
        meta: { title: 'Overview' },
      },
      {
        path: 'recommendations',
        name: 'recommendations',
        component: () => import('@/pages/RecommendationsPage.vue'),
        meta: { title: 'Recommendations' },
      },
      {
        path: 'lots',
        name: 'lots',
        component: () => import('@/pages/TaxLotsPage.vue'),
        meta: { title: 'Tax Lots' },
      },
      {
        path: 'policy',
        name: 'policy',
        component: () => import('@/pages/PolicyPage.vue'),
        meta: { title: 'Allocation Policy' },
      },
      {
        path: 'wash-sales',
        name: 'wash-sales',
        component: () => import('@/pages/WashSalesPage.vue'),
        meta: { title: 'Wash Sales' },
      },
      {
        path: 'activity',
        name: 'activity',
        component: () => import('@/pages/ActivityPage.vue'),
        meta: { title: 'Activity' },
      },
      {
        path: 'debug',
        name: 'debug',
        beforeEnter: () => enabled.value || '/',
        component: () => import('@/pages/DebugPage.vue'),
        meta: { title: 'Debug Tools' },
      },
    ],
  },

  // Always leave this as last one,
  {
    path: '/:catchAll(.*)*',
    component: () => import('@/pages/ErrorNotFound.vue'),
  },
];

export default routes;
