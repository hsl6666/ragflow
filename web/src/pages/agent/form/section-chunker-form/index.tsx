import NumberInput from '@/components/originui/number-input';
import { RAGFlowFormItem } from '@/components/ragflow-form';
import { Form } from '@/components/ui/form';
import { zodResolver } from '@hookform/resolvers/zod';
import { memo } from 'react';
import { useForm } from 'react-hook-form';
import { useTranslation } from 'react-i18next';
import { z } from 'zod';
import { initialSectionChunkerValues } from '../../constant/pipeline';
import { useFormValues } from '../../hooks/use-form-values';
import { useWatchFormChange } from '../../hooks/use-watch-form-change';
import { INextOperatorForm } from '../../interface';
import { buildOutputList } from '../../utils/build-output-list';
import { FormWrapper } from '../components/form-wrapper';
import { Output } from '../components/output';

const outputList = buildOutputList(initialSectionChunkerValues.outputs);

export const FormSchema = z.object({
  parent_level: z.coerce.number().int().min(1).max(4),
  min_fragment_chars: z.coerce.number().int().min(1),
});

export type SectionChunkerFormSchemaType = z.infer<typeof FormSchema>;

const SectionChunkerForm = ({ node }: INextOperatorForm) => {
  const { t } = useTranslation();
  const defaultValues = useFormValues(initialSectionChunkerValues, node);

  const form = useForm<SectionChunkerFormSchemaType>({
    defaultValues,
    resolver: zodResolver(FormSchema),
    mode: 'onChange',
  });

  useWatchFormChange(node?.id, form);

  return (
    <Form {...form}>
      <FormWrapper>
        <RAGFlowFormItem
          name="parent_level"
          label={t('flow.parentSectionLevel')}
          tooltip={t('flow.parentSectionLevelTip')}
          horizontal
        >
          {(field) => (
            <NumberInput
              value={field.value}
              onChange={field.onChange}
              min={1}
              max={4}
            />
          )}
        </RAGFlowFormItem>
        <RAGFlowFormItem
          name="min_fragment_chars"
          label={t('flow.minFragmentCharacters')}
          tooltip={t('flow.minFragmentCharactersTip')}
          horizontal
        >
          {(field) => (
            <NumberInput
              value={field.value}
              onChange={field.onChange}
              min={1}
            />
          )}
        </RAGFlowFormItem>
      </FormWrapper>
      <div className="p-5">
        <Output list={outputList}></Output>
      </div>
    </Form>
  );
};

export default memo(SectionChunkerForm);
